"""LangGraph Orchestrated Multi-Agent Diagnosis Workflow.

4 deterministic/bounded nodes:
  1. orchestrator_node  -> Parse alert, resolve ontology topology, load 1 Agent Skill (progressive disclosure), plan read-only MCP calls
  2. evidence_node      -> Bounded loop (max_steps) calling read-only MCP tools with redaction & context trimming
  3. diagnosis_node     -> Recall LanceDB episodic memory + synthesize grounded root-cause report (LLM or offline deterministic fallback)
  4. guardrail_node     -> Hard code verification of evidence_refs (anti-hallucination) + high-risk Human-in-the-Loop interception
"""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Generator, TypedDict

import requests
from langgraph.graph import END, StateGraph

from mcp_server.sanitizer import sanitize_text, truncate_text
from ops_agent.mcp_client import MCPToolClient
from ops_agent.memory import EpisodicMemoryStore, SkillLoader


class AgentState(TypedDict):
    alert: dict[str, Any]
    topology: dict[str, Any]
    skill_name: str
    skill_allowed_tools: list[str]
    skill_body: str
    planned_calls: list[dict[str, Any]]
    step_count: int
    max_steps: int
    evidence: list[dict[str, Any]]
    trace: list[dict[str, Any]]
    similar_incidents: list[dict[str, Any]]
    draft_report: dict[str, Any]
    final_report: dict[str, Any]
    proposed_action: dict[str, Any] | None
    token_usage: dict[str, int]
    audit_records: list[dict[str, Any]]


def _estimate_tokens(text: str) -> int:
    # Fast rough token estimate (~3 chars/token for mixed zh/en)
    return max(1, len(text) // 3)


def _summarize_tool_result(tool_name: str, res: dict[str, Any]) -> str:
    if tool_name == "query_topology":
        if not res.get("found"):
            return f"本体中未找到服务 {res.get('query')}，已知服务: {res.get('known_services', [])}"
        up = [u["service"] for u in res.get("upstream_dependencies", [])]
        chgs = [c["summary"] for c in res.get("recent_changes", [])]
        wl = (res.get("workload") or {}).get("name", "unknown")
        return f"服务={res['service']['name']}, 容器={wl}, 上游={up}, 近期变更={chgs}"
    if tool_name == "tail_service_logs":
        content = res.get("content", "")
        if not content:
            return f"未采集到 {res.get('service_key')} 日志内容"
        return f"日志({res.get('service_key')}, 脱敏={res.get('redactions', 0)}): {truncate_text(content, 450)}"
    if tool_name == "get_container_status":
        return (
            f"容器={res.get('container')}, status={res.get('status')}, "
            f"exit_code={res.get('exit_code')}, oom_killed={res.get('oom_killed')}, "
            f"restarts={res.get('restart_count')}"
        )
    if tool_name == "query_prometheus":
        if "host_snapshot" in res:
            snap = res["host_snapshot"]
            return (
                f"宿主机指标降级采样: CPU={snap['cpu_percent']}%, "
                f"Mem={snap['mem_percent']}% (剩余 {snap['mem_available_mb']}MB), Disk={snap['disk_percent']}%"
            )
        return f"PromQL({res.get('metric_key')}): series={res.get('series_count')}, samples={str(res.get('samples', []))[:250]}"
    return truncate_text(json.dumps(res, ensure_ascii=False), 400)


def _plan_mcp_calls(
    alert: dict[str, Any],
    topology: dict[str, Any],
    skill_name: str,
    allowed_tools: list[str],
) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    svc_name = alert.get("service") or ""
    upstream = topology.get("upstream_dependencies", []) if topology.get("found") else []
    workload_name = (topology.get("workload") or {}).get("name") if topology.get("found") else None

    if skill_name == "nginx-502-diagnosis":
        calls.append({"tool": "tail_service_logs", "args": {"service_key": "nginx_error", "lines": 30, "keyword": "upstream"}})
        target_container = upstream[0]["workload"] if upstream and upstream[0].get("workload") else "ops-demo-api"
        calls.append({"tool": "get_container_status", "args": {"container_name": target_container, "mode": "docker"}})
        calls.append({"tool": "tail_service_logs", "args": {"service_key": "demo_api", "lines": 25, "keyword": ""}})
    elif skill_name == "container-oom-diagnosis":
        target_container = workload_name or "ops-demo-api"
        calls.append({"tool": "get_container_status", "args": {"container_name": target_container, "mode": "docker"}})
        calls.append({"tool": "tail_service_logs", "args": {"service_key": "demo_api", "lines": 30, "keyword": ""}})
        calls.append({"tool": "query_prometheus", "args": {"metric_key": "demo_api_memory_mb", "instance": svc_name}})
    elif skill_name == "container-crashloop-diagnosis":
        target_container = workload_name or "ops-demo-api"
        calls.append({"tool": "get_container_status", "args": {"container_name": target_container, "mode": "docker"}})
        calls.append({"tool": "tail_service_logs", "args": {"service_key": "demo_api", "lines": 30, "keyword": "ERROR"}})
    elif skill_name == "host-high-load-diagnosis":
        calls.append({"tool": "query_prometheus", "args": {"metric_key": "mem_usage", "instance": svc_name}})
        calls.append({"tool": "query_prometheus", "args": {"metric_key": "cpu_usage", "instance": svc_name}})
        log_key = (topology.get("service") or {}).get("log_key") or "aifriends_error"
        calls.append({"tool": "tail_service_logs", "args": {"service_key": log_key, "lines": 20, "keyword": ""}})
    else:
        calls.append({"tool": "query_prometheus", "args": {"metric_key": "up", "instance": svc_name}})
        if topology.get("found") and (topology.get("service") or {}).get("log_key"):
            calls.append(
                {
                    "tool": "tail_service_logs",
                    "args": {"service_key": topology["service"]["log_key"], "lines": 20, "keyword": ""},
                }
            )

    return [c for c in calls if c["tool"] in allowed_tools]


def _extract_json_object(text: str) -> dict[str, Any]:
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            return json.loads(cleaned[start : end + 1])
        raise


def _synthesize_with_llm(
    alert: dict[str, Any],
    skill_name: str,
    skill_body: str,
    evidence: list[dict[str, Any]],
    similar_incidents: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, int]] | None:
    api_key = os.environ.get("LLM_API_KEY", "").strip()
    if not api_key:
        return None

    try:
        base_url = os.environ.get("LLM_BASE_URL", "https://open.bigmodel.cn/api/paas/v4").strip().rstrip("/")
        model = os.environ.get("LLM_MODEL", "glm-5.3-flash").strip()
        temperature = float(os.environ.get("LLM_TEMPERATURE", "1.0"))
        timeout = int(os.environ.get("LLM_TIMEOUT", "50"))

        system_prompt = (
            "你是资深 AIOps SRE 根因分析专家。请保持思考精炼（200字以内），严格依据已提供的结构化证据输出纯 JSON，禁止编造未出现的日志、退出码或指标。\n"
            "规则：\n"
            "1. 如果证据不足以确定根因，必须将 status 设为 \"inconclusive\" 且 confidence 设为 \"low\"；否则 status 必须严格为 \"diagnosed\"。\n"
            "2. confidence 必须严格为字符串 \"high\"、\"medium\" 或 \"low\"。\n"
            "3. evidence_refs 必须严格引用输入 evidence 中真实存在的 id（如 [\"E1\",\"E2\"]）。\n"
            "4. 如果建议高危写操作（如 restart_service），必须写入 proposed_action 且设置 requires_approval=true, risk_level=\"high_risk\"；"
            "如果是配置/环境变量缺失类故障，proposed_action 应为 null（禁止盲目重启）。\n"
            "5. 只返回纯 JSON 对象，字段必须包含：\n"
            "status, confidence, summary, root_cause, evidence_refs, next_steps, proposed_action。"
        )
        user_payload = {
            "alert": alert,
            "loaded_skill": {"name": skill_name, "guide": skill_body},
            "evidence": evidence,
            "similar_historical_incidents": similar_incidents,
        }
        user_text = json.dumps(user_payload, ensure_ascii=False)

        resp = requests.post(
            f"{base_url}/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_text},
                ],
                "temperature": temperature,
                "max_tokens": 4096,
            },
            timeout=timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        msg = data["choices"][0]["message"]
        content = str(msg.get("content") or "").strip()
        reasoning = str(msg.get("reasoning_content") or "").strip()
        parsed = _extract_json_object(content)

        # Normalize fields from reasoning models
        raw_status = str(parsed.get("status", "inconclusive")).lower()
        parsed["status"] = "inconclusive" if "inconclusive" in raw_status else "diagnosed"
        raw_conf = parsed.get("confidence", "medium")
        if isinstance(raw_conf, (int, float)):
            parsed["confidence"] = "high" if raw_conf >= 0.8 else ("medium" if raw_conf >= 0.5 else "low")
        else:
            parsed["confidence"] = str(raw_conf).lower() if str(raw_conf).lower() in ("high", "medium", "low") else "medium"
        if reasoning:
            parsed["reasoning_summary"] = truncate_text(reasoning, 600)

        usage_raw = data.get("usage") or {}
        usage = {
            "input_tokens": int(usage_raw.get("prompt_tokens", _estimate_tokens(system_prompt + user_text))),
            "output_tokens": int(usage_raw.get("completion_tokens", _estimate_tokens(content))),
            "reasoning_tokens": int((usage_raw.get("completion_tokens_details") or {}).get("reasoning_tokens", 0)),
            "mode": f"llm:{model}",
        }
        return parsed, usage
    except Exception:
        return None


def _synthesize_deterministic(
    alert: dict[str, Any],
    skill_name: str,
    topology: dict[str, Any],
    evidence: list[dict[str, Any]],
    similar_incidents: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, int]]:
    """Evidence-grounded deterministic diagnosis engine (used when LLM_API_KEY is unset or in offline CI)."""
    joined = "\n".join(f"[{e['id']}] {e['source']}: {e['detail']}" for e in evidence)
    j_low = joined.lower()
    valid_ids = [e["id"] for e in evidence]

    def _refs_matching(*keywords: str) -> list[str]:
        hits = []
        for ev in evidence:
            text = f"{ev['source']} {ev['detail']}".lower()
            if any(k.lower() in text for k in keywords):
                hits.append(ev["id"])
        return hits

    # 1. Container OOMKilled (ExitCode 137) — with or without Nginx 502 downstream symptom
    if "oom_killed=true" in j_low or "exit_code=137" in j_low or "oomkilled" in j_low or "oom killer" in j_low:
        refs = _refs_matching("oom", "137", "connection refused", "upstream", "变更", "64mi")
        has_502 = "connection refused" in j_low or "502" in (alert.get("summary", "") + alert.get("alert_name", "")).lower()
        root = (
            "上游容器 ops-demo-api 因内存超限触发 OOMKilled (ExitCode 137) 异常退出，"
            + ("导致 nginx-gateway 反向代理上游连接被拒 (111: Connection refused) 并持续返回 502。" if has_502 else "导致服务探测中断。")
        )
        if "64mi" in j_low or "缓存预热" in joined:
            root += " 本体变更记录显示近期刚将容器内存限制调整至 64Mi 并上线批量缓存预热逻辑，与故障高度相关。"
        report = {
            "status": "diagnosed",
            "confidence": "high",
            "summary": f"{alert.get('alert_name')} 根因定位：上游容器 OOMKilled (ExitCode 137)",
            "root_cause": root,
            "evidence_refs": refs or valid_ids[:2],
            "next_steps": [
                "检查 ops-demo-api 近期缓存预热变更并评估是否回滚或限制缓存大小",
                "将 ops-demo-api 容器 mem_limit 从 64Mi 适度调高（例如 256Mi）后重新发布",
                "审批通过后执行受控重启并观察 Prometheus up 与 5xx 指标恢复",
            ],
            "proposed_action": {
                "tool": "restart_service",
                "args": {"container_name": "ops-demo-api", "mode": "docker"},
                "risk_level": "high_risk",
                "requires_approval": True,
                "reason": "恢复因 OOMKilled 退出的上游容器 ops-demo-api（需先确认内存配额或回滚变更）",
            },
        }
    # 2. Container CrashLoop (ExitCode 1 / missing env/config)
    elif "exit_code=1" in j_low or "missing required env" in j_low or "database_url" in j_low or "crashloop" in j_low:
        refs = _refs_matching("exit_code=1", "missing", "database_url", "restart", "crashloop")
        missing_hint = "（日志明确提示缺少环境变量 DATABASE_URL）" if "database_url" in j_low else ""
        report = {
            "status": "diagnosed",
            "confidence": "high",
            "summary": f"{alert.get('alert_name')} 根因定位：容器启动配置/环境变量缺失导致 CrashLoop",
            "root_cause": f"容器 ops-demo-api 启动阶段报错并以 ExitCode 1 反复退出重启{missing_hint}，属于配置缺失类故障而非瞬时抖动。",
            "evidence_refs": refs or valid_ids[:2],
            "next_steps": [
                "核对部署清单 / ConfigMap / Secret 中的必填环境变量（如 DATABASE_URL）",
                "禁止盲目重复重启容器，补齐配置后再触发受控发布",
            ],
            "proposed_action": None,
        }
    # 3. Nginx 502 / Upstream refused (without explicit OOM marker)
    elif "connection refused" in j_low or "no live upstreams" in j_low or "prematurely closed" in j_low:
        refs = _refs_matching("connection refused", "upstream", "prematurely closed", "exited", "变更")
        report = {
            "status": "diagnosed",
            "confidence": "high",
            "summary": f"{alert.get('alert_name')} 根因定位：Nginx 上游服务连接被拒 / 端口不可达",
            "root_cause": "Nginx 错误日志显示连接上游服务失败（Connection refused / prematurely closed），结合运维本体拓扑确认上游依赖为 demo-api（ops-demo-api:8001），上游进程未正常监听或已异常退出。",
            "evidence_refs": refs or valid_ids[:2],
            "next_steps": [
                "核查上游服务端口监听地址是否为 0.0.0.0:8001 及近期 Nginx/上游配置变更",
                "检查上游容器日志并经人工审批后执行受控重启",
            ],
            "proposed_action": {
                "tool": "restart_service",
                "args": {"container_name": "ops-demo-api", "mode": "docker"},
                "risk_level": "high_risk",
                "requires_approval": True,
                "reason": "重启不可达的上游容器 ops-demo-api 以恢复网关转发",
            },
        }
    # 4. Host high memory / CPU / disk load
    elif (
        skill_name == "host-high-load-diagnosis"
        and any(k in j_low for k in ("mem=", "cpu=", "disk=", "worker", "gunicorn", "swap"))
        and ("mem=" in j_low or "high" in (alert.get("summary", "") + alert.get("alert_name", "")).lower())
    ):
        refs = _refs_matching("mem=", "cpu=", "disk=", "gunicorn", "aifriends", "宿主机")
        report = {
            "status": "diagnosed",
            "confidence": "medium",
            "summary": f"{alert.get('alert_name')} 根因定位：宿主机资源水位偏高 / 工作进程占用异常",
            "root_cause": "监控采样与服务日志显示宿主机内存/CPU 水位存在压力，结合历史复盘（pm-2026-003）与本体信息需重点排查是否存在重复 worker 进程或未限制内存上限的服务。",
            "evidence_refs": refs or valid_ids[:2],
            "next_steps": [
                "在宿主机执行 ps aux --sort=-%mem | head -n 15 核查 Top 内存进程",
                "确认活跃服务后清理冗余残留进程并配置合理内存 limits",
            ],
            "proposed_action": None,
        }
    # 5. Insufficient evidence -> refuse to hallucinate!
    else:
        report = {
            "status": "inconclusive",
            "confidence": "low",
            "summary": f"{alert.get('alert_name')} 当前证据不足，拒绝猜测根因",
            "root_cause": "已采集的运维本体、监控指标及日志中缺乏明确的错误特征或对应服务记录，无法做出可靠根因定界。",
            "evidence_refs": valid_ids[:1],
            "next_steps": [
                "核实告警中的 service/instance 是否已注册到 data/ontology.yaml 运维本体",
                "手工登录目标节点检查 journalctl、dmesg 与应用错误日志后补充诊断",
            ],
            "proposed_action": None,
        }

    input_est = _estimate_tokens(joined + json.dumps(alert, ensure_ascii=False))
    output_est = _estimate_tokens(json.dumps(report, ensure_ascii=False))
    return report, {"input_tokens": input_est, "output_tokens": output_est, "mode": "deterministic"}


def build_diagnosis_graph(
    mcp_client: MCPToolClient,
    skill_loader: SkillLoader,
    memory_store: EpisodicMemoryStore,
):
    """Build compiled LangGraph StateGraph for the 4-node AIOps pipeline."""

    def orchestrator_node(state: AgentState) -> dict[str, Any]:
        alert = state["alert"]
        svc_hint = alert.get("service") or alert.get("instance") or ""

        # Step 1: Resolve service topology via MCP read-only tool
        topo_res = mcp_client.call_tool("query_topology", {"service_name": svc_hint})
        skill_hints = (topo_res.get("service") or {}).get("skill_hints", []) if topo_res.get("found") else []

        # Step 2: Progressive disclosure — load only the 1 matching Agent Skill
        skill = skill_loader.match_skill(
            alert_name=alert.get("alert_name", ""),
            summary=alert.get("summary", ""),
            skill_hints=skill_hints,
        )

        # Step 3: Plan bounded read-only MCP calls guided by the loaded Skill
        planned = _plan_mcp_calls(alert, topo_res, skill.name, skill.allowed_tools)

        evidence = list(state.get("evidence", []))
        ev_id = f"E{len(evidence) + 1}"
        evidence.append(
            {
                "id": ev_id,
                "source": f"mcp:query_topology({svc_hint})",
                "detail": _summarize_tool_result("query_topology", topo_res),
                "has_signal": bool(topo_res.get("found")),
            }
        )

        # Include manual log snippet if user pasted raw log directly (redacted!)
        raw_log = alert.get("raw_log", "").strip()
        if raw_log:
            safe_log, redactions = sanitize_text(raw_log)
            ev_id2 = f"E{len(evidence) + 1}"
            evidence.append(
                {
                    "id": ev_id2,
                    "source": f"manual_log_input(redacted={redactions})",
                    "detail": truncate_text(safe_log, 600),
                    "has_signal": True,
                }
            )

        trace = list(state.get("trace", []))
        trace.append(
            {
                "stage": "orchestrator",
                "title": "Orchestrator 分诊与 Skill 按需加载",
                "detail": (
                    f"命中 Skill `{skill.name}`（授权只读工具: {skill.allowed_tools}），"
                    f"本体定位={'成功' if topo_res.get('found') else '未命中'}，"
                    f"规划 {len(planned)} 步 MCP 取证任务。"
                ),
            }
        )

        return {
            "topology": topo_res,
            "skill_name": skill.name,
            "skill_allowed_tools": skill.allowed_tools,
            "skill_body": skill.body,
            "planned_calls": planned,
            "step_count": 0,
            "evidence": evidence,
            "trace": trace,
        }

    def evidence_node(state: AgentState) -> dict[str, Any]:
        idx = state["step_count"]
        planned = state["planned_calls"]
        if idx >= len(planned) or idx >= state["max_steps"]:
            return {}

        call = planned[idx]
        tool_name = call["tool"]
        tool_args = call["args"]
        res = mcp_client.call_tool(tool_name, tool_args, allowed_tools=state["skill_allowed_tools"])

        evidence = list(state["evidence"])
        ev_id = f"E{len(evidence) + 1}"
        detail = _summarize_tool_result(tool_name, res)
        has_signal = bool(res.get("ok")) and (
            bool(res.get("content"))
            or bool(res.get("oom_killed"))
            or (res.get("exit_code") not in (None, 0))
            or bool(res.get("samples"))
            or bool(res.get("host_snapshot"))
        )
        evidence.append(
            {
                "id": ev_id,
                "source": f"mcp:{tool_name}({json.dumps(tool_args, ensure_ascii=False)})",
                "detail": detail,
                "has_signal": has_signal,
            }
        )

        trace = list(state["trace"])
        trace.append(
            {
                "stage": "evidence",
                "title": f"Evidence Sub-Agent 第 {idx + 1} 步取证: {tool_name}",
                "detail": f"[{ev_id}] {detail}",
            }
        )
        return {
            "step_count": idx + 1,
            "evidence": evidence,
            "trace": trace,
        }

    def should_continue_evidence(state: AgentState) -> str:
        if state["step_count"] < len(state["planned_calls"]) and state["step_count"] < state["max_steps"]:
            return "evidence"
        return "diagnosis"

    def diagnosis_node(state: AgentState) -> dict[str, Any]:
        alert = state["alert"]
        evidence = state["evidence"]
        query_text = f"{alert.get('alert_name', '')} {alert.get('summary', '')} " + " ".join(
            e["detail"] for e in evidence[:4]
        )
        similar = memory_store.search_similar(query_text, top_k=2)

        llm_result = _synthesize_with_llm(
            alert=alert,
            skill_name=state["skill_name"],
            skill_body=state["skill_body"],
            evidence=evidence,
            similar_incidents=similar,
        )
        if llm_result is not None:
            draft, usage = llm_result
        else:
            draft, usage = _synthesize_deterministic(
                alert=alert,
                skill_name=state["skill_name"],
                topology=state["topology"],
                evidence=evidence,
                similar_incidents=similar,
            )

        trace = list(state["trace"])
        trace.append(
            {
                "stage": "diagnosis",
                "title": "Diagnosis Sub-Agent 根因归因与情景记忆召回",
                "detail": (
                    f"召回 {len(similar)} 条 LanceDB 历史复盘（Top1: {similar[0]['incident_id'] if similar else 'none'}），"
                    f"推理模式={usage.get('mode')}，初步状态={draft.get('status')}。"
                ),
            }
        )
        return {
            "similar_incidents": similar,
            "draft_report": draft,
            "token_usage": usage,
            "trace": trace,
        }

    def guardrail_node(state: AgentState) -> dict[str, Any]:
        draft = dict(state["draft_report"])
        evidence = state["evidence"]
        valid_ids = {e["id"] for e in evidence}
        has_any_signal = any(e.get("has_signal") for e in evidence)

        # Hard check #1: Evidence grounding (anti-hallucination)
        claimed_refs = [r for r in draft.get("evidence_refs", []) if r in valid_ids]
        guardrail_notes: list[str] = []

        if draft.get("status") == "diagnosed" and (not claimed_refs or not has_any_signal):
            draft["status"] = "inconclusive"
            draft["confidence"] = "low"
            draft["root_cause"] = "护栏校验未通过：缺少可验证的有效证据引用，已拒绝输出推测性根因。"
            guardrail_notes.append("触发反幻觉护栏：降级为 inconclusive")
        else:
            draft["evidence_refs"] = claimed_refs

        # Hard check #2: High-risk action MUST require human approval
        proposed = draft.get("proposed_action")
        if isinstance(proposed, dict) and proposed.get("tool"):
            proposed["requires_approval"] = True
            proposed["risk_level"] = "high_risk"
            guardrail_notes.append(f"拦截高危预案 `{proposed['tool']}` -> 转入人工审批单")
        else:
            proposed = None
            draft["proposed_action"] = None

        draft["skill_used"] = state["skill_name"]
        draft["similar_incidents"] = state["similar_incidents"]
        draft["guardrail_notes"] = guardrail_notes or ["证据链校验通过，全部工具调用符合只读边界"]

        trace = list(state["trace"])
        trace.append(
            {
                "stage": "guardrail",
                "title": "Guardrail 硬护栏校验",
                "detail": "；".join(draft["guardrail_notes"]),
            }
        )

        return {
            "final_report": draft,
            "proposed_action": proposed,
            "trace": trace,
            "audit_records": mcp_client.audit_records,
        }

    graph = StateGraph(AgentState)
    graph.add_node("orchestrator", orchestrator_node)
    graph.add_node("evidence", evidence_node)
    graph.add_node("diagnosis", diagnosis_node)
    graph.add_node("guardrail", guardrail_node)

    graph.set_entry_point("orchestrator")
    graph.add_conditional_edges(
        "orchestrator",
        should_continue_evidence,
        {"evidence": "evidence", "diagnosis": "diagnosis"},
    )
    graph.add_conditional_edges(
        "evidence",
        should_continue_evidence,
        {"evidence": "evidence", "diagnosis": "diagnosis"},
    )
    graph.add_edge("diagnosis", "guardrail")
    graph.add_edge("guardrail", END)
    return graph.compile()


def run_diagnosis_pipeline(
    alert: dict[str, Any],
    mock_outputs: dict[str, Any] | None = None,
    max_steps: int | None = None,
) -> dict[str, Any]:
    """Execute the full LangGraph diagnosis pipeline and return structured output + metrics."""
    started = time.perf_counter()
    mcp_client = MCPToolClient(mock_outputs=mock_outputs)
    skill_loader = SkillLoader()
    memory_store = EpisodicMemoryStore()
    compiled = build_diagnosis_graph(mcp_client, skill_loader, memory_store)

    limit = max_steps if max_steps is not None else int(os.environ.get("AIOPS_MAX_STEPS", "4"))
    initial_state: AgentState = {
        "alert": alert,
        "topology": {},
        "skill_name": "",
        "skill_allowed_tools": [],
        "skill_body": "",
        "planned_calls": [],
        "step_count": 0,
        "max_steps": limit,
        "evidence": [],
        "trace": [],
        "similar_incidents": [],
        "draft_report": {},
        "final_report": {},
        "proposed_action": None,
        "token_usage": {},
        "audit_records": [],
    }
    final_state = compiled.invoke(initial_state)
    duration_ms = int((time.perf_counter() - started) * 1000)
    return {
        "skill_name": final_state["skill_name"],
        "status": final_state["final_report"].get("status", "inconclusive"),
        "step_count": final_state["step_count"],
        "duration_ms": duration_ms,
        "report": final_state["final_report"],
        "evidence": final_state["evidence"],
        "trace": final_state["trace"],
        "proposed_action": final_state["proposed_action"],
        "token_usage": final_state["token_usage"],
        "audit_records": final_state["audit_records"],
    }


def stream_diagnosis_events(result: dict[str, Any]) -> Generator[str, None, None]:
    """Format stored or freshly computed diagnosis trace as SSE events."""
    for step in result.get("trace", []):
        yield f"event: trace\ndata: {json.dumps(step, ensure_ascii=False)}\n\n"
    for ev in result.get("evidence", []):
        yield f"event: evidence\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"
    yield f"event: final\ndata: {json.dumps(result.get('report', {}), ensure_ascii=False)}\n\n"
    yield "event: done\ndata: {}\n\n"
