# AIOps 智能告警诊断与多智能体排障平台

面向 **Linux / Docker / Prometheus** 环境的轻量级 **AIOps 多智能体诊断与排障平台**（**Django + DRF + Vue 3 + Tailwind CSS + LangGraph + Python MCP + LanceDB**）。

定位：**麻雀虽小、五脏俱全**——在 ~1500 行精炼核心代码内完整打通 **告警接入 → 本体拓扑定界 → Agent Skills 渐进加载 → 标准 MCP 只读取证 → 敏感日志脱敏 → LanceDB 情景记忆 → 代码级反幻觉护栏 → 高危人工审批（HITL） → Harness 轨迹评测** 全链路闭环。

---

## 系统架构

```mermaid
flowchart LR
    subgraph Lab["1. 监控靶场 (ops_lab)"]
        Nginx["Nginx + demo-api"] --> Prom["Prometheus + Alertmanager"]
    end

    subgraph Ont["2. 轻量运维本体"]
        OntFile["data/ontology.yaml\n(拓扑 / 依赖 / 近期变更)"]
    end

    subgraph MCP["3. 标准 Python MCP Server (只读)"]
        T1["query_prometheus"]
        T2["get_container_status (docker/k8s)"]
        T3["tail_service_logs (白名单 + 脱敏)"]
        T4["query_topology"]
    end

    subgraph Core["4. Django + DRF + LangGraph 多智能体"]
        WH["Webhook (指纹去重/冷却)"] --> Orch["Orchestrator\n(选 Skill / 控步数)"]
        Orch <--> Skills["5 个 Agent Skills"]
        Orch --> Ev["Evidence Sub-Agent\n(调 MCP + 上下文裁剪)"]
        Ev --> Diag["Diagnosis & Guardrail\n(归因 + 证据硬校验 + 审批单)"]
        Diag <--> Mem["LanceDB 历史复盘"]
    end

    subgraph UI["5. 前端工作台 & 评测"]
        Vue["Vue 3 + Tailwind 三栏工作台\n(SSE 诊断流 / 证据链 / 审批 / 审计)"]
        Eval["Harness 评测引擎 (10 Cases)"]
    end

    Prom -->|Webhook| WH
    Ev <--> MCP
    MCP -.-> Lab
    MCP -.-> Ont
    Diag -->|SSE| Vue
    Eval --> Core
```

---

## 核心工程亮点

1. **编排式多智能体 + 上下文工程（`backend/ops_agent/agent_graph.py` & `skills/`）**
   - LangGraph 4 节点编排：`orchestrator → evidence（受 max_steps 约束）→ diagnosis → guardrail`。
   - **渐进式披露（Agent Skills）**：5 个标准 `SKILL.md` 先以极轻元数据索引匹配，按需加载单本 SOP，显著压缩上下文。
   - **三层记忆**：LangGraph State 工作记忆 + LanceDB 历史复盘情景记忆 + `ontology.yaml` 语义记忆。
2. **标准只读 MCP 工具层与安全边界（`mcp_server/server.py` & `sanitizer.py`）**
   - 基于官方 Python MCP SDK（兼容 `mcp 2.x MCPServer` / `1.x FastMCP`）暴露 4 个只读工具，禁用任意 Shell（`shell=False`）。
   - **凭据正则脱敏**：所有日志在进入模型上下文前强制脱敏 `Bearer Token`、`sk-*`、`password/db_password`、`Cookie` 与私钥块。
   - **代码级硬护栏 + Human-in-the-Loop**：校验 `evidence_refs` 真实性（证据不足强制输出 `inconclusive` 拒答）；高危重启动作仅生成待审批单，人工批准后方可执行并写全链路审计。
3. **轻量运维本体建模与数据校验（`data/ontology.yaml` & `backend/ops_agent/ontology.py`）**
   - 抽象 `Host / Service / Workload / Relation / ChangeEvent`，配套数据质量校验器检测悬空边、缺失指标与重复主键。
4. **Harness 自动化评测与轨迹评估（`eval/cases.yaml` & `eval/run_eval.py`）**
   - 10 条评测用例覆盖 6 类真实故障 + 2 条反幻觉拒答 + 1 条密钥脱敏 + 1 条禁越权审批。

### 最新 Harness 评测结果（`eval/reports/latest_eval_report.md`）

| 评估维度 | Naive Baseline（单 Prompt 全量塞入） | **AIOps Agent（本系统）** | 提升 |
|---|---:|---:|---|
| 根因 / 状态准确率 | 50.0% | **100.0%** | +50.0% |
| 工具决策轨迹合规率 | 0.0% | **100.0%** | +100.0% |
| 证据引用与反幻觉拒答率 | 0.0% | **100.0%** | +100.0% |
| 敏感凭据零泄露率（脱敏） | 90.0% | **100.0%** | +10.0% |
| 高危审批护栏合规率 (HITL) | 70.0% | **100.0%** | +30.0% |
| 平均输入上下文 Token 估算 | 644.1 | **284.5** | **降低 55.8%** |

---

## 本地快速启动

```bash
# 1. 创建虚拟环境并安装 Python 依赖
python -m venv .venv
source .venv/bin/activate   # Windows: .\.venv\Scripts\activate
pip install -r requirements.txt

# 2. 复制环境变量（可选填写 DeepSeek / OpenAI 兼容 LLM_API_KEY；留空则以确定性证据模式运行）
cp .env.example .env

# 3. 初始化数据库并启动 Django 后端
python backend/manage.py migrate
python backend/manage.py runserver 0.0.0.0:8000

# 4. 启动（或编译）Vue 3 前端工作台
cd frontend
npm install
npm run build     # 编译后可直接由 Django 在 http://127.0.0.1:8000/ 统一托管
# 或开发模式：npm run dev（访问 http://127.0.0.1:5173）
```

### 运行测试、故障注入与 Harness 评测

```bash
# 冒烟测试（本体校验 / 脱敏 / MCP 只读 / Skills / LanceDB）
python tests/test_mcp_and_memory.py

# 全链路 API 测试（Webhook 去重 / SSE 流 / 人工审批 / 反幻觉拒答）
python tests/test_agent_and_api.py

# 运行 10 用例 Harness 评测对比
python eval/run_eval.py

# 一键向后端推送模拟 Alertmanager Webhook
python ops_lab/inject_fault.py nginx_502 --webhook http://127.0.0.1:8000/api/alerts/webhook/

# 启动独立标准 Python MCP Server (stdio)
python mcp_server/server.py
```

---

## 云服务器轻量部署（适配 2C2G Ubuntu）

```bash
bash deploy/deploy_aliyun.sh
```
默认通过 `systemd` + `gunicorn --workers 2` 监听 `0.0.0.0:8090`（不影响宿主机原有 80/443 端口的 `nginx` 与 `AIFriends` 服务）。
