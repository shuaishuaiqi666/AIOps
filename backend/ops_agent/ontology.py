"""Lightweight Ops Ontology loader, topology/change resolver, and data-quality validator."""

from __future__ import annotations

from pathlib import Path
from typing import Any
import yaml


DEFAULT_ONTOLOGY_PATH = Path(__file__).resolve().parents[2] / "data" / "ontology.yaml"


class OntologyStore:
    """In-memory graph view over data/ontology.yaml for Agent semantic memory."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path else DEFAULT_ONTOLOGY_PATH
        self.data: dict[str, Any] = self._load()

    def _load(self) -> dict[str, Any]:
        with self.path.open("r", encoding="utf-8") as fh:
            return yaml.safe_load(fh) or {}

    def reload(self) -> None:
        self.data = self._load()

    def _index_by_id(self, section: str) -> dict[str, dict[str, Any]]:
        return {item["id"]: item for item in self.data.get(section, []) if "id" in item}

    def find_service(self, name_or_id: str) -> dict[str, Any] | None:
        needle = (name_or_id or "").strip().lower()
        for svc in self.data.get("services", []):
            if svc.get("id", "").lower() == needle or svc.get("name", "").lower() == needle:
                return svc
        for svc in self.data.get("services", []):
            if needle and (needle in svc.get("name", "").lower() or needle in svc.get("id", "").lower()):
                return svc
        return None

    def query_topology(self, service_name: str) -> dict[str, Any]:
        """Return target service, workload, host, upstream/downstream relations, and recent changes."""
        svc = self.find_service(service_name)
        if not svc:
            return {
                "found": False,
                "query": service_name,
                "known_services": [s["name"] for s in self.data.get("services", [])],
            }

        svc_id = svc["id"]
        workloads = self._index_by_id("workloads")
        hosts = self._index_by_id("hosts")
        services = self._index_by_id("services")

        workload = workloads.get(svc.get("workload_id", ""))
        host = hosts.get(workload.get("host_id", "")) if workload else None

        upstream: list[dict[str, Any]] = []
        downstream: list[dict[str, Any]] = []
        related_service_ids = {svc_id}

        for rel in self.data.get("relations", []):
            if rel.get("source") == svc_id and rel.get("relation") == "proxies_to":
                tgt = services.get(rel["target"])
                if tgt:
                    tgt_wl = workloads.get(tgt.get("workload_id", ""))
                    upstream.append(
                        {
                            "service": tgt["name"],
                            "service_id": tgt["id"],
                            "port": tgt.get("port"),
                            "workload": tgt_wl["name"] if tgt_wl else None,
                            "log_key": tgt.get("log_key"),
                            "detail": rel.get("detail", ""),
                        }
                    )
                    related_service_ids.add(tgt["id"])
            elif rel.get("target") == svc_id and rel.get("relation") == "proxies_to":
                src = services.get(rel["source"])
                if src:
                    downstream.append({"service": src["name"], "service_id": src["id"]})

        recent_changes = [
            chg
            for chg in self.data.get("change_events", [])
            if chg.get("service_id") in related_service_ids
        ]

        return {
            "found": True,
            "service": {
                "id": svc_id,
                "name": svc["name"],
                "tier": svc.get("tier"),
                "port": svc.get("port"),
                "owner": svc.get("owner"),
                "log_key": svc.get("log_key"),
                "metrics": svc.get("metrics", []),
                "skill_hints": svc.get("skill_hints", []),
            },
            "workload": workload,
            "host": host,
            "upstream_dependencies": upstream,
            "downstream_callers": downstream,
            "recent_changes": recent_changes,
        }

    def validate(self) -> dict[str, Any]:
        """Run data-quality checks: dangling relations, orphan services, missing metrics/workloads."""
        hosts = self._index_by_id("hosts")
        services = self._index_by_id("services")
        workloads = self._index_by_id("workloads")
        all_ids = set(hosts) | set(services) | set(workloads)

        errors: list[str] = []
        warnings: list[str] = []

        # 1. Duplicate ID check per section
        for sec in ("hosts", "services", "workloads"):
            seen: set[str] = set()
            for item in self.data.get(sec, []):
                item_id = item.get("id")
                if not item_id:
                    errors.append(f"[{sec}] 存在缺少 id 的实体记录")
                elif item_id in seen:
                    errors.append(f"[{sec}] 存在重复 id: {item_id}")
                else:
                    seen.add(item_id)

        # 2. Service -> Workload & Metrics check
        for svc_id, svc in services.items():
            wl_id = svc.get("workload_id")
            if not wl_id or wl_id not in workloads:
                errors.append(f"[service:{svc_id}] workload_id 无效或缺失: {wl_id}")
            if not svc.get("metrics"):
                warnings.append(f"[service:{svc_id}] 未绑定任何监控指标 (metrics 为空)")

        # 3. Workload -> Host check
        for wl_id, wl in workloads.items():
            host_id = wl.get("host_id")
            if not host_id or host_id not in hosts:
                errors.append(f"[workload:{wl_id}] host_id 无效或缺失: {host_id}")

        # 4. Relation dangling pointer check
        for idx, rel in enumerate(self.data.get("relations", [])):
            if rel.get("source") not in all_ids:
                errors.append(f"[relation#{idx}] 悬空 source: {rel.get('source')}")
            if rel.get("target") not in all_ids:
                errors.append(f"[relation#{idx}] 悬空 target: {rel.get('target')}")

        # 5. ChangeEvent -> Service check
        for chg in self.data.get("change_events", []):
            if chg.get("service_id") not in services:
                warnings.append(f"[change:{chg.get('id')}] 关联了未知服务: {chg.get('service_id')}")

        total_checks = max(1, len(services) + len(workloads) + len(self.data.get("relations", [])))
        completeness = round(max(0.0, 1.0 - len(errors) / total_checks) * 100, 1)

        return {
            "valid": len(errors) == 0,
            "completeness_pct": completeness,
            "counts": {
                "hosts": len(hosts),
                "services": len(services),
                "workloads": len(workloads),
                "relations": len(self.data.get("relations", [])),
                "change_events": len(self.data.get("change_events", [])),
            },
            "errors": errors,
            "warnings": warnings,
        }


if __name__ == "__main__":
    import json

    store = OntologyStore()
    print("=== Ontology Quality Check ===")
    print(json.dumps(store.validate(), ensure_ascii=False, indent=2))
    print("\n=== Sample Topology: nginx-gateway ===")
    print(json.dumps(store.query_topology("nginx-gateway"), ensure_ascii=False, indent=2))
