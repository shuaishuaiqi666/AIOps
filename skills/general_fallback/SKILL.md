---
name: general-fallback-diagnosis
description: 通用兜底排障 Skill，适用于未命中专项规则的告警；严格遵循证据不足即拒答原则
trigger_alerts:
  - UnknownAlert
  - GeneralIncident
allowed_tools:
  - query_topology
  - query_prometheus
  - tail_service_logs
---
## 排查流程
1. 先调用 `query_topology` 确认告警涉及的服务是否存在于运维本体中。
2. 尝试调用 `query_prometheus("up")` 获取基础存活状态。
3. 如果既无法在本体中定位服务、又没有足够的日志/指标证据，**禁止猜测根因**，必须将诊断状态标记为 `inconclusive` 并列出建议人工补充的检查命令。
