---
name: host-high-load-diagnosis
description: 诊断宿主机 CPU/内存/磁盘高负载、Swap 抖动或重复工作进程导致的性能退化
trigger_alerts:
  - HostHighCPU
  - HostHighMemory
  - HostDiskFull
allowed_tools:
  - query_prometheus
  - query_topology
  - tail_service_logs
---
## 排查流程
1. 调用 `query_prometheus("mem_usage")` 与 `query_prometheus("cpu_usage")` 获取当前主机 CPU、内存与磁盘水位。
2. 调用 `query_topology` 定位运行在该主机上的关键服务与内存配额。
3. 结合服务日志排查是否存在异常并发、内存泄漏或重复进程占用资源。
4. 输出降级/扩容或清理建议；任何进程清理或重启动作须经人工审批。
