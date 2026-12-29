---
name: nginx-502-diagnosis
description: 诊断 Nginx 502 Bad Gateway / 高 5xx 告警，定位上游服务不可达、连接拒绝或上游崩溃
trigger_alerts:
  - NginxHigh5xx
  - NginxBadGateway
  - UpstreamConnectionRefused
allowed_tools:
  - query_topology
  - tail_service_logs
  - get_container_status
  - query_prometheus
---
## 排查流程（渐进式只读取证）
1. 调用 `query_topology("nginx-gateway")` 定位上游依赖服务、容器名与近 30 分钟变更记录。
2. 调用 `tail_service_logs(service_key="nginx_error", keyword="upstream")` 确认具体报错（如 `111: Connection refused` 或 `prematurely closed`）。
3. 调用 `get_container_status` 检查上游容器（如 `ops-demo-api`）是否退出、是否出现 `exit_code=137`（OOMKilled）或频繁重启。
4. 如有必要，调用 `tail_service_logs(service_key="demo_api")` 交叉验证上游报错原因。
5. 若确认上游容器异常停止或 OOM，输出结构化根因与证据引用，并生成需人工审批的重启/扩容预案（绝不自动执行）。
