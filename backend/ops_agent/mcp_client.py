"""MCP tool client wrapper with Skill allowlist enforcement, timing, and audit logging."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import time
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from mcp_server.sanitizer import sanitize_text, truncate_text  # noqa: E402
from mcp_server.server import READ_ONLY_TOOL_REGISTRY  # noqa: E402


class MCPToolClient:
    """Executes read-only MCP tools with Skill-scoped permission checks and audit trails."""

    def __init__(self, mock_outputs: dict[str, Any] | None = None, max_chars: int = 1200) -> None:
        self.mock_outputs = mock_outputs or {}
        self.max_chars = max_chars
        self.audit_records: list[dict[str, Any]] = []

    def call_tool(
        self,
        tool_name: str,
        args: dict[str, Any],
        allowed_tools: list[str] | None = None,
    ) -> dict[str, Any]:
        started = time.perf_counter()

        # Defense-in-depth #1: Must exist in read-only MCP registry
        if tool_name not in READ_ONLY_TOOL_REGISTRY:
            rec = self._record(
                tool_name=tool_name,
                permission="blocked",
                args=args,
                output={"ok": False, "error": f"工具 '{tool_name}' 未注册或属于高危写操作，禁止 Agent 自动执行"},
                latency_ms=0,
                success=False,
                error_msg="Blocked non-read-only or unregistered tool",
            )
            return rec["result"]

        # Defense-in-depth #2: Must be permitted by the active Agent Skill
        if allowed_tools is not None and tool_name not in allowed_tools:
            rec = self._record(
                tool_name=tool_name,
                permission="read_only",
                args=args,
                output={"ok": False, "error": f"当前 Skill 未授权调用工具 '{tool_name}'"},
                latency_ms=0,
                success=False,
                error_msg="Tool disallowed by active Skill",
            )
            return rec["result"]

        try:
            if tool_name in self.mock_outputs:
                mock_val = self.mock_outputs[tool_name]
                if callable(mock_val):
                    raw_res = mock_val(**args)
                elif isinstance(mock_val, str):
                    sanitized, redactions = sanitize_text(mock_val)
                    raw_res = {
                        "ok": True,
                        "source": "mock_harness",
                        "redactions": redactions,
                        "content": truncate_text(sanitized, self.max_chars),
                    }
                else:
                    raw_res = mock_val
            else:
                fn = READ_ONLY_TOOL_REGISTRY[tool_name]["fn"]
                raw_res = fn(**args)

            # Final safety pass: ensure serialized output is always sanitized & bounded
            raw_json = json.dumps(raw_res, ensure_ascii=False)
            safe_json, extra_redactions = sanitize_text(raw_json)
            safe_res = json.loads(safe_json)
            if isinstance(safe_res, dict) and extra_redactions > 0:
                safe_res["redactions"] = int(safe_res.get("redactions", 0)) + extra_redactions

            latency_ms = int((time.perf_counter() - started) * 1000)
            ok = bool(safe_res.get("ok", True)) if isinstance(safe_res, dict) else True
            rec = self._record(
                tool_name=tool_name,
                permission="read_only",
                args=args,
                output=safe_res,
                latency_ms=latency_ms,
                success=ok,
                error_msg="" if ok else str(safe_res.get("error", "")),
            )
            return rec["result"]
        except Exception as exc:
            latency_ms = int((time.perf_counter() - started) * 1000)
            err_res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            rec = self._record(
                tool_name=tool_name,
                permission="read_only",
                args=args,
                output=err_res,
                latency_ms=latency_ms,
                success=False,
                error_msg=str(exc),
            )
            return rec["result"]

    def _record(
        self,
        tool_name: str,
        permission: str,
        args: dict[str, Any],
        output: Any,
        latency_ms: int,
        success: bool,
        error_msg: str,
    ) -> dict[str, Any]:
        summary_str = truncate_text(json.dumps(output, ensure_ascii=False), max_chars=500)
        entry = {
            "tool_name": tool_name,
            "permission": permission,
            "args": args,
            "output_summary": summary_str,
            "latency_ms": latency_ms,
            "success": success,
            "error_msg": error_msg,
            "result": output,
        }
        self.audit_records.append(entry)
        return entry
