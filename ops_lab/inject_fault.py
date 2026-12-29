"""Fault injection & Alertmanager webhook simulator for local/live testing.

Usage:
  python ops_lab/inject_fault.py nginx_502 --webhook http://127.0.0.1:8000/api/alerts/webhook/
  python ops_lab/inject_fault.py container_oom --webhook http://127.0.0.1:8000/api/alerts/webhook/
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path
import json
import requests

LOG_DIR = Path(__file__).resolve().parent / "logs"

SCENARIOS = {
    "nginx_502": {
        "fingerprint": "fp-nginx-502-demo",
        "alertname": "NginxHigh5xx",
        "severity": "critical",
        "service": "nginx-gateway",
        "instance": "ops-nginx:8080",
        "summary": "nginx-gateway 出现连续 502 Bad Gateway 错误，错误率 42%",
        "nginx_log": (
            '2026/12/29 19:40:11 [error] 29#29: *184 connect() failed (111: Connection refused) '
            'while connecting to upstream, client: 10.0.0.12, server: localhost, '
            'request: "GET /api/health HTTP/1.1", upstream: "http://172.18.0.2:8001/health", '
            'Authorization: Bearer sk-live-secret-99887766\n'
            '2026/12/29 19:40:12 [error] 29#29: *185 no live upstreams while connecting to upstream, '
            'client: 10.0.0.12, request: "GET /api/orders HTTP/1.1"\n'
        ),
        "api_log": (
            "2026-12-29 19:39:58 ERROR [demo-api] MemoryError: failed allocating cache buffer (64Mi limit)\n"
            "2026-12-29 19:39:59 FATAL [demo-api] Process killed by kernel OOM killer (exit_code=137)\n"
        ),
    },
    "container_oom": {
        "fingerprint": "fp-demo-api-oom",
        "alertname": "DemoApiDown",
        "severity": "critical",
        "service": "demo-api",
        "instance": "ops-demo-api:8001",
        "summary": "demo-api 容器异常退出 (ExitCode 137 / OOMKilled)",
        "nginx_log": (
            '2026/12/29 19:42:01 [error] 29#29: *210 upstream prematurely closed connection '
            'while reading response header from upstream, upstream: "http://172.18.0.2:8001/api/items"\n'
        ),
        "api_log": (
            "2026-12-29 19:41:55 INFO [demo-api] Preloading batch cache payload size=58MB "
            "db_password=super_secret_pw_123\n"
            "2026-12-29 19:41:59 ERROR [demo-api] Container reached cgroup memory.max=67108864 -> OOMKilled (137)\n"
        ),
    },
    "crashloop": {
        "fingerprint": "fp-demo-api-crashloop",
        "alertname": "ContainerCrashLoop",
        "severity": "critical",
        "service": "demo-api",
        "instance": "ops-demo-api:8001",
        "summary": "ops-demo-api 10 分钟内连续重启 6 次 (CrashLoopBackOff)",
        "nginx_log": "",
        "api_log": (
            "2026-12-29 19:45:01 ERROR [demo-api] Startup failed: missing required env DATABASE_URL\n"
            "2026-12-29 19:45:01 INFO [demo-api] Process exited with code 1\n"
        ),
    },
}


def write_sample_logs(scenario_key: str) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    cfg = SCENARIOS[scenario_key]
    if cfg["nginx_log"]:
        (LOG_DIR / "error.log").write_text(cfg["nginx_log"], encoding="utf-8")
    if cfg["api_log"]:
        (LOG_DIR / "demo_api.log").write_text(cfg["api_log"], encoding="utf-8")


def build_alertmanager_payload(scenario_key: str) -> dict:
    cfg = SCENARIOS[scenario_key]
    return {
        "receiver": "aiops-webhook",
        "status": "firing",
        "alerts": [
            {
                "status": "firing",
                "fingerprint": cfg["fingerprint"],
                "labels": {
                    "alertname": cfg["alertname"],
                    "severity": cfg["severity"],
                    "service": cfg["service"],
                    "instance": cfg["instance"],
                },
                "annotations": {
                    "summary": cfg["summary"],
                    "description": f"Fault injected via ops_lab/inject_fault.py ({scenario_key})",
                },
                "startsAt": datetime.now(timezone.utc).isoformat(),
            }
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Inject fault logs and send Alertmanager webhook")
    parser.add_argument("scenario", choices=list(SCENARIOS.keys()))
    parser.add_argument("--webhook", default="http://127.0.0.1:8000/api/alerts/webhook/")
    parser.add_argument("--dry-run", action="store_true", help="Write logs and print payload without HTTP POST")
    args = parser.parse_args()

    write_sample_logs(args.scenario)
    payload = build_alertmanager_payload(args.scenario)

    if args.dry_run:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return

    resp = requests.post(args.webhook, json=payload, timeout=15)
    print(f"HTTP {resp.status_code}: {resp.text}")


if __name__ == "__main__":
    main()
