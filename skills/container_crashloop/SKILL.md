---
name: container-crashloop-diagnosis
description: 诊断容器 CrashLoopBackOff / 反复退出重启（ExitCode 1、缺失环境变量或启动命令错误）
trigger_alerts:
  - ContainerCrashLoop
  - PodCrashLoopBackOff
allowed_tools:
  - query_topology
  - get_container_status
  - tail_service_logs
---
## 排查流程
1. 调用 `get_container_status` 确认 `restart_count` 增长与非零退出码（例如 `exit_code=1`）。
2. 调用 `tail_service_logs` 抓取最近一次启动失败日志（重点识别配置缺失、环境变量缺失、端口冲突、依赖连接失败）。
3. 调用 `query_topology` 关联近期变更记录，确认是否由最近配置/镜像发布引发。
4. 若是缺少配置或环境变量，禁止盲目重复重启，应明确指出缺失项并给出修复配置建议。
