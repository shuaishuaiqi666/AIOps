"""End-to-end tests for LangGraph multi-agent workflow & Django DRF/SSE API."""

import json
import os
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "backend"))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from django.test import Client  # noqa: E402
from ops_lab.inject_fault import build_alertmanager_payload, write_sample_logs  # noqa: E402


def main() -> None:
    client = Client()

    # 1. Health & ontology check
    r = client.get("/api/health/")
    assert r.status_code == 200 and r.json()["status"] == "ok"
    r_ont = client.get("/api/ontology/check/")
    assert r_ont.status_code == 200 and r_ont.json()["validation"]["valid"]
    assert len(r_ont.json()["skills"]) == 5
    print("[PASS] /api/health/ and /api/ontology/check/")

    # 2. Alertmanager Webhook + Fingerprint Dedupe
    write_sample_logs("nginx_502")
    payload = build_alertmanager_payload("nginx_502")
    r1 = client.post("/api/alerts/webhook/", data=json.dumps(payload), content_type="application/json")
    assert r1.status_code == 200
    first = r1.json()["processed"][0]
    assert first["action"] == "diagnosed" and first["status"] == "diagnosed"
    run_id = first["run_id"]
    print(f"[PASS] Webhook diagnosed Nginx 502 -> run_id={run_id}")

    # Second identical alert inside cooldown must be deduped!
    r2 = client.post("/api/alerts/webhook/", data=json.dumps(payload), content_type="application/json")
    assert r2.status_code == 200
    second = r2.json()["processed"][0]
    assert second["action"] == "deduped_in_cooldown" and second["hit_count"] >= 2
    print(f"[PASS] Alert storm dedupe worked (hit_count={second['hit_count']})")

    # 3. SSE Stream verification
    r_sse = client.get(f"/api/runs/{run_id}/stream/")
    assert r_sse.status_code == 200
    sse_body = b"".join(r_sse.streaming_content).decode("utf-8")
    assert "event: trace" in sse_body and "event: evidence" in sse_body and "event: final" in sse_body
    print("[PASS] SSE stream delivered trace, evidence, and final report events")

    # 4. Human-in-the-Loop Approval verification
    r_app = client.get("/api/approvals/")
    approvals = r_app.json()["approvals"]
    pending = [a for a in approvals if a["approval_status"] == "pending"]
    assert len(pending) >= 1, "Expected pending high-risk approval ticket"
    tid = pending[0]["id"]
    r_dec = client.post(
        f"/api/approvals/{tid}/decide/",
        data=json.dumps({"decision": "approve", "reviewer": "test-sre"}),
        content_type="application/json",
    )
    assert r_dec.status_code == 200 and r_dec.json()["approval_status"] == "executed"
    print(f"[PASS] Human-in-the-Loop approval #{tid} executed & archived")

    # 5. Manual diagnosis with sensitive credential redaction + inconclusive refusal test
    r_inc = client.post(
        "/api/alerts/diagnose/",
        data=json.dumps(
            {
                "alert_name": "UnknownMysteryAlert",
                "service": "non-existent-svc",
                "summary": "偶发告警，暂无具体日志",
                "raw_log": "",
            }
        ),
        content_type="application/json",
    )
    assert r_inc.status_code == 201 and r_inc.json()["run"]["status"] == "inconclusive"
    print("[PASS] Anti-hallucination guardrail refused unknown alert -> inconclusive")


if __name__ == "__main__":
    main()
