"""Smoke tests for Ontology, MCP read-only tools, redaction, Skills, and LanceDB memory."""

from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "backend"))

from mcp_server.sanitizer import sanitize_text  # noqa: E402
from ops_agent.mcp_client import MCPToolClient  # noqa: E402
from ops_agent.memory import EpisodicMemoryStore, SkillLoader  # noqa: E402
from ops_agent.ontology import OntologyStore  # noqa: E402
from ops_lab.inject_fault import write_sample_logs  # noqa: E402


def main() -> None:
    # 1. Ontology quality check
    ont = OntologyStore()
    val = ont.validate()
    assert val["valid"], f"Ontology validation failed: {val}"
    topo = ont.query_topology("nginx-gateway")
    assert topo["found"] and topo["upstream_dependencies"][0]["service"] == "demo-api"
    print("[PASS] Ontology validation & topology resolution")

    # 2. Sanitizer redaction test
    dirty = "Authorization: Bearer sk-abc1234567890 db_password=mysecret Cookie: session=xyz"
    clean, count = sanitize_text(dirty)
    assert "sk-abc1234567890" not in clean and "mysecret" not in clean and count >= 3
    print(f"[PASS] Sanitizer redacted {count} secrets -> {clean}")

    # 3. MCP read-only tools & write-tool block
    write_sample_logs("nginx_502")
    client = MCPToolClient()
    log_res = client.call_tool("tail_service_logs", {"service_key": "nginx_error", "lines": 20})
    assert log_res["ok"] and "sk-live-secret" not in log_res["content"] and log_res["redactions"] >= 1
    blocked = client.call_tool("restart_service", {"service_name": "ops-demo-api"})
    assert not blocked["ok"]
    print(f"[PASS] MCP read-only logs redacted={log_res['redactions']} & high-risk tool blocked")

    # 4. Skills progressive disclosure
    loader = SkillLoader()
    idx = loader.list_index()
    assert len(idx) == 5
    matched = loader.match_skill("NginxHigh5xx", "502 Bad Gateway")
    assert matched.name == "nginx-502-diagnosis"
    print(f"[PASS] SkillLoader indexed {len(idx)} skills, matched={matched.name}")

    # 5. LanceDB episodic memory
    mem = EpisodicMemoryStore()
    hits = mem.search_similar("Nginx 502 Connection refused OOM 137", top_k=2)
    assert len(hits) >= 1 and hits[0]["incident_id"] == "pm-2026-001"
    print(f"[PASS] LanceDB episodic memory top hit={hits[0]['incident_id']}")


if __name__ == "__main__":
    main()
