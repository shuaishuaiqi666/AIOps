"""Layered Memory & Agent Skills loader.

- Semantic Memory (Skills): Progressive disclosure over skills/*/SKILL.md
- Episodic Memory (LanceDB): Vector store for historical incident postmortems
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import math
from pathlib import Path
import re
from typing import Any
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILLS_DIR = REPO_ROOT / "skills"
LANCEDB_DIR = REPO_ROOT / "data" / "lancedb"
VECTOR_DIM = 128


@dataclass
class SkillSpec:
    name: str
    description: str
    trigger_alerts: list[str]
    allowed_tools: list[str]
    body: str
    path: str


class SkillLoader:
    """Progressive disclosure loader: index metadata first, load full SOP body on demand."""

    def __init__(self, skills_dir: Path | None = None) -> None:
        self.skills_dir = skills_dir or SKILLS_DIR
        self._skills: dict[str, SkillSpec] = {}
        self.reload()

    def reload(self) -> None:
        self._skills.clear()
        if not self.skills_dir.exists():
            return
        for md_file in sorted(self.skills_dir.glob("*/SKILL.md")):
            raw = md_file.read_text(encoding="utf-8")
            meta, body = self._parse_frontmatter(raw)
            name = meta.get("name", md_file.parent.name)
            self._skills[name] = SkillSpec(
                name=name,
                description=meta.get("description", ""),
                trigger_alerts=list(meta.get("trigger_alerts", [])),
                allowed_tools=list(meta.get("allowed_tools", [])),
                body=body.strip(),
                path=str(md_file.relative_to(REPO_ROOT)),
            )

    @staticmethod
    def _parse_frontmatter(raw: str) -> tuple[dict[str, Any], str]:
        if raw.startswith("---"):
            parts = raw.split("---", 2)
            if len(parts) == 3:
                return yaml.safe_load(parts[1]) or {}, parts[2]
        return {}, raw

    def list_index(self) -> list[dict[str, Any]]:
        """Lightweight metadata index (low token footprint for Orchestrator)."""
        return [
            {
                "name": s.name,
                "description": s.description,
                "trigger_alerts": s.trigger_alerts,
                "allowed_tools": s.allowed_tools,
            }
            for s in self._skills.values()
        ]

    def match_skill(self, alert_name: str, summary: str = "", skill_hints: list[str] | None = None) -> SkillSpec:
        """Select the best-matching Skill deterministically before injecting its body."""
        a_low = (alert_name or "").lower()
        s_low = (summary or "").lower()

        # 1. Exact trigger_alerts match
        for spec in self._skills.values():
            if any(t.lower() == a_low for t in spec.trigger_alerts):
                return spec

        # 2. Keyword match on alert name + summary
        combined = f"{a_low} {s_low}"
        if "502" in combined or "bad gateway" in combined or "5xx" in combined:
            if "nginx-502-diagnosis" in self._skills:
                return self._skills["nginx-502-diagnosis"]
        if "oom" in combined or "137" in combined or "memory" in combined or "内存" in combined:
            if "container-oom-diagnosis" in self._skills:
                return self._skills["container-oom-diagnosis"]
        if "crashloop" in combined or "重启" in combined or "exit code 1" in combined:
            if "container-crashloop-diagnosis" in self._skills:
                return self._skills["container-crashloop-diagnosis"]
        if "cpu" in combined or "disk" in combined or "磁盘" in combined or "负载" in combined:
            if "host-high-load-diagnosis" in self._skills:
                return self._skills["host-high-load-diagnosis"]

        # 3. Ontology skill_hints fallback
        for hint in skill_hints or []:
            if hint in self._skills:
                return self._skills[hint]

        # 4. General fallback
        return self._skills.get("general-fallback-diagnosis") or next(iter(self._skills.values()))


def _local_hash_embedding(text: str, dim: int = VECTOR_DIM) -> list[float]:
    """Deterministic lightweight char/word n-gram embedding (zero external model download)."""
    vec = [0.0] * dim
    cleaned = re.sub(r"\s+", " ", (text or "").lower()).strip()
    if not cleaned:
        return vec
    tokens = re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]", cleaned)
    ngrams = list(tokens) + [f"{tokens[i]}_{tokens[i+1]}" for i in range(len(tokens) - 1)]
    for tok in ngrams:
        digest = hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "little") % dim
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [round(v / norm, 6) for v in vec]


SEED_POSTMORTEMS = [
    {
        "incident_id": "pm-2026-001",
        "alert_name": "NginxHigh5xx",
        "service": "nginx-gateway",
        "root_cause": "上游容器 ops-demo-api 因缓存预热超过 64Mi 内存限制触发 OOMKilled (ExitCode 137)，导致 Nginx 报错 Connection refused (502)。",
        "resolution": "先确认上游内存限制并回滚或优化批量缓存预热，经人工审批后调大 mem_limit 并重启 ops-demo-api。",
    },
    {
        "incident_id": "pm-2026-002",
        "alert_name": "ContainerCrashLoop",
        "service": "demo-api",
        "root_cause": "发布新配置时遗漏关键环境变量 DATABASE_URL，导致容器启动即返回 ExitCode 1 并陷入 CrashLoopBackOff。",
        "resolution": "不要盲目重启，补全 ConfigMap/Secret 中的 DATABASE_URL 后重新发布。",
    },
    {
        "incident_id": "pm-2026-003",
        "alert_name": "HostHighMemory",
        "service": "aifriends-backend",
        "root_cause": "宿主机同时运行多组重复的 gunicorn worker 进程，耗尽可用物理内存并触发 Swap 抖动。",
        "resolution": "定位活跃 socket 对应的主进程，经人工确认后清理残留重复 worker 并配置合理并发数。",
    },
]


class EpisodicMemoryStore:
    """LanceDB-backed episodic memory for historical incident postmortems."""

    TABLE_NAME = "incident_postmortems"

    def __init__(self, db_dir: Path | None = None) -> None:
        self.db_dir = db_dir or LANCEDB_DIR
        self.db_dir.mkdir(parents=True, exist_ok=True)
        self._db = None
        self._table = None
        self._fallback_rows: list[dict[str, Any]] = []
        self._init_store()

    def _init_store(self) -> None:
        try:
            import lancedb

            self._db = lancedb.connect(str(self.db_dir))
            existing = self._db.table_names()
            if self.TABLE_NAME in existing:
                self._table = self._db.open_table(self.TABLE_NAME)
            else:
                rows = [self._make_row(item) for item in SEED_POSTMORTEMS]
                self._table = self._db.create_table(self.TABLE_NAME, data=rows)
        except Exception:
            self._table = None
            self._fallback_rows = [self._make_row(item) for item in SEED_POSTMORTEMS]

    @staticmethod
    def _make_row(item: dict[str, Any]) -> dict[str, Any]:
        searchable = f"{item.get('alert_name','')} {item.get('service','')} {item.get('root_cause','')} {item.get('resolution','')}"
        return {
            "incident_id": item["incident_id"],
            "alert_name": item.get("alert_name", ""),
            "service": item.get("service", ""),
            "root_cause": item.get("root_cause", ""),
            "resolution": item.get("resolution", ""),
            "vector": _local_hash_embedding(searchable),
        }

    def add_postmortem(self, incident_id: str, alert_name: str, service: str, root_cause: str, resolution: str) -> None:
        row = self._make_row(
            {
                "incident_id": incident_id,
                "alert_name": alert_name,
                "service": service,
                "root_cause": root_cause,
                "resolution": resolution,
            }
        )
        if self._table is not None:
            self._table.add([row])
        else:
            self._fallback_rows.append(row)

    def search_similar(self, query: str, top_k: int = 2) -> list[dict[str, Any]]:
        qvec = _local_hash_embedding(query)
        if self._table is not None:
            hits = self._table.search(qvec).limit(top_k).to_list()
            return [
                {
                    "incident_id": h["incident_id"],
                    "alert_name": h["alert_name"],
                    "service": h["service"],
                    "root_cause": h["root_cause"],
                    "resolution": h["resolution"],
                }
                for h in hits
            ]

        scored = []
        for row in self._fallback_rows:
            sim = sum(a * b for a, b in zip(qvec, row["vector"]))
            scored.append((sim, row))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [
            {
                "incident_id": r["incident_id"],
                "alert_name": r["alert_name"],
                "service": r["service"],
                "root_cause": r["root_cause"],
                "resolution": r["resolution"],
            }
            for _, r in scored[:top_k]
        ]
