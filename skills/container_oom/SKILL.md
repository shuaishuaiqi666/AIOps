---
name: container-oom-diagnosis
description: 诊断容器 OOMKilled (ExitCode 137) 与内存超限导致的进程终止或服务不可用
trigger_alerts:
  - DemoApiDown
  - DemoApiHighMemory
  - ContainerOOMKilled
allowed_tools:
  - query_topology
  - get_container_status
  - tail_service_logs
  - query_prometheus
---
## 排查流程
1. 调用 `query_topology` 检查目标容器配置的内存上限及近期是否发生版本/配置变更。
2. 调用 `get_container_status` 核实 `oom_killed=true`、`exit_code=137` 及重启次数。
3. 调用 `tail_service_logs(service_key="demo_api")` 检查内存飙升前的业务动作（如缓存预热、大对象加载）。
4. 调用 `query_prometheus("demo_api_memory_mb")` 或 `query_prometheus("mem_usage")` 获取资源水位证据。
5. 建议优先回滚引发内存暴涨的近期变更或调大 `mem_limit`，高危重启操作须走人工审批单。
