"""RESTful + SSE API views for AIOps Agent platform."""

from __future__ import annotations

from datetime import timedelta
import hashlib
import json
import os
import time
from typing import Any

from django.http import StreamingHttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response

from ops_agent.agent_graph import run_diagnosis_pipeline, stream_diagnosis_events
from ops_agent.memory import EpisodicMemoryStore, SkillLoader
from ops_agent.models import AlertEvent, AuditAndApproval, DiagnosisRun
from ops_agent.ontology import OntologyStore

COOLDOWN_SECONDS = int(os.environ.get("AIOPS_ALERT_COOLDOWN_SECONDS", "300"))
ALLOWED_RESTART_CONTAINERS = {"ops-demo-api", "ops-nginx"}


def _serialize_alert(alert: AlertEvent, include_runs: bool = False) -> dict[str, Any]:
    latest = alert.runs.first()
    data: dict[str, Any] = {
        "id": alert.id,
        "fingerprint": alert.fingerprint,
        "alert_name": alert.alert_name,
        "severity": alert.severity,
        "service": alert.service,
        "instance": alert.instance,
        "summary": alert.summary,
        "status": alert.status,
        "hit_count": alert.hit_count,
        "first_seen_at": alert.first_seen_at.isoformat(),
        "last_seen_at": alert.last_seen_at.isoformat(),
        "latest_run_id": latest.id if latest else None,
        "latest_root_cause": latest.root_cause if latest else "",
        "latest_skill": latest.skill_name if latest else "",
    }
    if include_runs:
        data["runs"] = [_serialize_run(r) for r in alert.runs.all()[:5]]
    return data


def _serialize_run(run: DiagnosisRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "alert_id": run.alert_id,
        "skill_name": run.skill_name,
        "status": run.status,
        "step_count": run.step_count,
        "duration_ms": run.duration_ms,
        "root_cause": run.root_cause,
        "confidence": run.confidence,
        "report": run.report_json,
        "trace": run.trace_json,
        "evidence": run.evidence_json,
        "token_usage": run.token_usage,
        "created_at": run.created_at.isoformat(),
        "audits": [
            {
                "id": a.id,
                "record_type": a.record_type,
                "tool_name": a.tool_name,
                "permission": a.permission,
                "args": a.args_json,
                "output_summary": a.output_summary,
                "latency_ms": a.latency_ms,
                "success": a.success,
                "approval_status": a.approval_status,
                "reviewer": a.reviewer,
                "execution_output": a.execution_output,
                "created_at": a.created_at.isoformat(),
            }
            for a in run.audits.all()
        ],
    }


def _persist_diagnosis(alert: AlertEvent, raw_log: str = "") -> DiagnosisRun:
    alert.status = "diagnosing"
    alert.save(update_fields=["status"])

    alert_dict = {
        "alert_name": alert.alert_name,
        "severity": alert.severity,
        "service": alert.service,
        "instance": alert.instance,
        "summary": alert.summary,
        "raw_log": raw_log,
    }
    result = run_diagnosis_pipeline(alert_dict)
    report = result["report"]

    run = DiagnosisRun.objects.create(
        alert=alert,
        skill_name=result["skill_name"],
        status=result["status"],
        step_count=result["step_count"],
        duration_ms=result["duration_ms"],
        root_cause=report.get("root_cause", ""),
        confidence=report.get("confidence", "low"),
        report_json=report,
        trace_json=result["trace"],
        evidence_json=result["evidence"],
        token_usage=result["token_usage"],
    )

    for rec in result["audit_records"]:
        AuditAndApproval.objects.create(
            run=run,
            record_type="tool_audit",
            tool_name=rec["tool_name"],
            permission=rec["permission"],
            args_json=rec["args"],
            output_summary=rec["output_summary"],
            latency_ms=rec["latency_ms"],
            success=rec["success"],
            approval_status="n/a",
        )

    proposed = result.get("proposed_action")
    if isinstance(proposed, dict) and proposed.get("tool"):
        AuditAndApproval.objects.create(
            run=run,
            record_type="approval",
            tool_name=proposed["tool"],
            permission="high_risk",
            args_json=proposed.get("args", {}),
            output_summary=proposed.get("reason", "高危处置需人工确认"),
            approval_status="pending",
        )

    alert.status = "diagnosed" if result["status"] == "diagnosed" else "inconclusive"
    alert.save(update_fields=["status"])
    return run


@api_view(["GET"])
def health_check(request):
    llm_on = bool(os.environ.get("LLM_API_KEY", "").strip())
    return Response(
        {
            "status": "ok",
            "service": "aiops-agent-backend",
            "llm_configured": llm_on,
            "llm_model": os.environ.get("LLM_MODEL", "glm-5.3-flash") if llm_on else "deterministic",
        }
    )


@api_view(["POST"])
def alertmanager_webhook(request):
    """Receive Alertmanager webhook with fingerprint dedupe + cooldown storm protection."""
    payload = request.data if isinstance(request.data, dict) else {}
    alerts_in = payload.get("alerts", [])
    if not isinstance(alerts_in, list) or not alerts_in:
        return Response({"error": "payload 中缺少 alerts 数组"}, status=status.HTTP_400_BAD_REQUEST)

    now = timezone.now()
    cooldown_cutoff = now - timedelta(seconds=COOLDOWN_SECONDS)
    processed: list[dict[str, Any]] = []

    for item in alerts_in:
        labels = item.get("labels", {})
        annotations = item.get("annotations", {})
        alert_name = labels.get("alertname", "UnknownAlert")
        service = labels.get("service", "")
        instance = labels.get("instance", "")
        severity = labels.get("severity", "warning")
        summary = annotations.get("summary") or annotations.get("description") or alert_name
        fp = item.get("fingerprint") or hashlib.sha1(f"{alert_name}:{service}:{instance}".encode()).hexdigest()[:16]

        if item.get("status") == "resolved":
            AlertEvent.objects.filter(fingerprint=fp).update(status="resolved", last_seen_at=now)
            processed.append({"fingerprint": fp, "action": "resolved"})
            continue

        existing = AlertEvent.objects.filter(fingerprint=fp, last_seen_at__gte=cooldown_cutoff).first()
        if existing:
            existing.hit_count += 1
            existing.last_seen_at = now
            existing.save(update_fields=["hit_count", "last_seen_at"])
            processed.append(
                {
                    "alert_id": existing.id,
                    "fingerprint": fp,
                    "action": "deduped_in_cooldown",
                    "hit_count": existing.hit_count,
                }
            )
            continue

        alert = AlertEvent.objects.create(
            fingerprint=fp,
            alert_name=alert_name,
            severity=severity,
            service=service,
            instance=instance,
            summary=summary,
            raw_payload=item,
            status="firing",
        )
        run = _persist_diagnosis(alert)
        processed.append(
            {
                "alert_id": alert.id,
                "run_id": run.id,
                "fingerprint": fp,
                "action": "diagnosed",
                "status": run.status,
            }
        )

    return Response({"processed": processed}, status=status.HTTP_200_OK)


@api_view(["POST"])
def manual_diagnose(request):
    """Trigger immediate diagnosis from UI or pasted error log."""
    body = request.data if isinstance(request.data, dict) else {}
    alert_name = (body.get("alert_name") or "ManualIncident").strip()
    service = (body.get("service") or "").strip()
    instance = (body.get("instance") or service).strip()
    severity = (body.get("severity") or "critical").strip()
    summary = (body.get("summary") or alert_name).strip()
    raw_log = (body.get("raw_log") or "").strip()

    fp = f"manual-{hashlib.sha1(f'{alert_name}:{service}:{time.time()}'.encode()).hexdigest()[:12]}"
    alert = AlertEvent.objects.create(
        fingerprint=fp,
        alert_name=alert_name,
        severity=severity,
        service=service,
        instance=instance,
        summary=summary,
        raw_payload={"source": "manual_ui", "has_raw_log": bool(raw_log)},
        status="firing",
    )
    run = _persist_diagnosis(alert, raw_log=raw_log)
    return Response(
        {
            "alert": _serialize_alert(alert),
            "run": _serialize_run(run),
        },
        status=status.HTTP_201_CREATED,
    )


@api_view(["GET"])
def list_alerts(request):
    alerts = AlertEvent.objects.all()[:50]
    return Response({"alerts": [_serialize_alert(a) for a in alerts]})


@api_view(["GET"])
def alert_detail(request, alert_id: int):
    alert = get_object_or_404(AlertEvent, id=alert_id)
    return Response(_serialize_alert(alert, include_runs=True))


def stream_run_sse(request, run_id: int):
    """SSE endpoint streaming step-by-step multi-agent trace, evidence, and final report."""
    run = get_object_or_404(DiagnosisRun, id=run_id)
    payload = {
        "trace": run.trace_json,
        "evidence": run.evidence_json,
        "report": run.report_json,
    }

    def _event_gen():
        for chunk in stream_diagnosis_events(payload):
            yield chunk
            time.sleep(0.12)

    resp = StreamingHttpResponse(_event_gen(), content_type="text/event-stream; charset=utf-8")
    resp["Cache-Control"] = "no-cache"
    resp["X-Accel-Buffering"] = "no"
    return resp


@api_view(["GET"])
def list_approvals(request):
    items = AuditAndApproval.objects.filter(record_type="approval")[:50]
    return Response(
        {
            "approvals": [
                {
                    "id": a.id,
                    "run_id": a.run_id,
                    "alert_id": a.run.alert_id,
                    "alert_name": a.run.alert.alert_name,
                    "tool_name": a.tool_name,
                    "args": a.args_json,
                    "reason": a.output_summary,
                    "approval_status": a.approval_status,
                    "reviewer": a.reviewer,
                    "execution_output": a.execution_output,
                    "created_at": a.created_at.isoformat(),
                    "decided_at": a.decided_at.isoformat() if a.decided_at else None,
                }
                for a in items
            ]
        }
    )


@api_view(["POST"])
def decide_approval(request, approval_id: int):
    """Human-in-the-Loop approval gate for high-risk remediation actions."""
    ticket = get_object_or_404(AuditAndApproval, id=approval_id, record_type="approval")
    if ticket.approval_status != "pending":
        return Response(
            {"error": f"该审批单已处于 {ticket.approval_status} 状态"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    body = request.data if isinstance(request.data, dict) else {}
    decision = (body.get("decision") or "").lower()
    reviewer = (body.get("reviewer") or "sre-oncall").strip()
    if decision not in ("approve", "reject"):
        return Response({"error": "decision 必须是 approve 或 reject"}, status=status.HTTP_400_BAD_REQUEST)

    ticket.reviewer = reviewer
    ticket.decided_at = timezone.now()

    if decision == "reject":
        ticket.approval_status = "rejected"
        ticket.execution_output = f"人工审批拒绝执行 {ticket.tool_name}"
        ticket.save()
        return Response({"id": ticket.id, "approval_status": ticket.approval_status, "execution_output": ticket.execution_output})

    # Approved -> execute allowlisted remediation safely
    container_name = (ticket.args_json or {}).get("container_name", "")
    if ticket.tool_name == "restart_service" and container_name in ALLOWED_RESTART_CONTAINERS:
        try:
            import docker

            client = docker.from_env(timeout=3)
            c = client.containers.get(container_name)
            c.restart(timeout=5)
            ticket.execution_output = f"[LIVE] 已安全重启容器 {container_name}"
        except Exception as exc:
            ticket.execution_output = (
                f"[SIMULATED] 审批通过，Docker Daemon 未在本地运行 ({type(exc).__name__})，"
                f"已记录受控重启指令: docker restart {container_name}"
            )
    else:
        ticket.execution_output = f"[BLOCKED] 目标 {container_name} 不在允许重启白名单内，未执行。"

    ticket.approval_status = "executed"
    ticket.save()

    # Archive confirmed incident into LanceDB episodic memory for future recall
    try:
        mem = EpisodicMemoryStore()
        mem.add_postmortem(
            incident_id=f"run-{ticket.run_id}",
            alert_name=ticket.run.alert.alert_name,
            service=ticket.run.alert.service,
            root_cause=ticket.run.root_cause,
            resolution=ticket.execution_output,
        )
    except Exception:
        pass

    return Response(
        {
            "id": ticket.id,
            "approval_status": ticket.approval_status,
            "reviewer": ticket.reviewer,
            "execution_output": ticket.execution_output,
        }
    )


@api_view(["GET"])
def list_audit_logs(request):
    items = AuditAndApproval.objects.all()[:80]
    return Response(
        {
            "audits": [
                {
                    "id": a.id,
                    "run_id": a.run_id,
                    "record_type": a.record_type,
                    "tool_name": a.tool_name,
                    "permission": a.permission,
                    "args": a.args_json,
                    "output_summary": a.output_summary,
                    "latency_ms": a.latency_ms,
                    "success": a.success,
                    "approval_status": a.approval_status,
                    "created_at": a.created_at.isoformat(),
                }
                for a in items
            ]
        }
    )


@api_view(["GET"])
def ontology_check(request):
    store = OntologyStore()
    loader = SkillLoader()
    return Response(
        {
            "validation": store.validate(),
            "ontology": store.data,
            "skills": loader.list_index(),
        }
    )
