# AIOps 智能告警诊断与多智能体排障平台

面向 Linux / Docker / Prometheus 环境的轻量级 **AIOps 多智能体诊断平台**（Django + DRF + Vue 3 + LangGraph + Python MCP + LanceDB）。

## 核心特性
- **编排式多智能体（LangGraph）**：主控编排（Orchestrator）→ 只读取证（Evidence）→ 归因与代码级护栏（Diagnosis & Guardrail）。
- **标准 Python MCP 工具层**：通过官方 MCP SDK 封装 Prometheus 指标、容器状态、脱敏日志、拓扑查询等只读工具，禁用任意 Shell（`shell=False`）。
- **上下文工程 + Agent Skills**：5 个故障排障 `SKILL.md` 渐进式按需加载 + 工具返回裁剪脱敏。
- **分层记忆 + 轻量运维本体**：LangGraph State（工作记忆）+ LanceDB（历史复盘情景记忆）+ `data/ontology.yaml`（服务拓扑/变更语义记忆与质量校验）。
- **安全护栏与 Harness 评测**：告警指纹去重、敏感凭据正则脱敏、证据链硬校验防幻觉、高危预案人工审批（Human-in-the-Loop）以及 10 用例自动化评测对比引擎。

## 快速开始
（随开发进度持续补充完整启动命令与评测数据）
