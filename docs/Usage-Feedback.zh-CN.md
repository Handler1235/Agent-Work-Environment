# AWE 本地使用日志与反馈

在任务收尾、恢复对账或明确补收历史时运行采集命令。运行原工具沿用正式 Provider 接口。采集、查询和导出只读取明确选择的证据及本机日志目录。

~~~powershell
python -B usage/awe_usage.py --state-root $state collect --project engineering --task $task --codex-events $events --web-receipt $webReceipt
python -B usage/awe_usage.py --state-root $state report --project engineering --origin live --format markdown
python -B usage/awe_usage.py --state-root $state feedback --project engineering --category recovery --note '按原请求回读后解决了确认超时。'
python -B usage/awe_usage.py --state-root $state export --project engineering --output usage-feedback.json
~~~

通过 `--state-root` 指定现有可写目录。可使用 AWE 状态根，也可用已授权的工程工作区目录承载日志。指定 `--task` 后使用该任务原始版本、绑定、工作 ID 和同目录 Provider 引用。原始引用是关联证据。分别传入原 Codex JSONL、Web 回执、RC6 回包及文件工具回执可获得各自的执行观察。缺少来源时报告覆盖不足。

历史验收使用 `--origin historical`，合成验收使用 `--origin synthetic`。当前任务默认使用 `live`。同一原生会话增量补收用相同作用域。多个原始 CLI 实例使用同一 Codex 线程时，应为每次运行指定不同的 `--session`，在补收同一次运行时复用其标签。

查询支持项目、时间范围、工具、版本、错误及来源。`report --events` 提供本地派生事件历史。效果未知的既有记录保留，迟到回执追加。统计分开显示所得执行观察、实际调用、效果与独立核验。Provider 回执中的业务效果字段仍按它的原始语义记录。模型 Token 来自可读取的原始终态，未观测值保留为空。

脱敏导出采用固定标签的汇总数字。日志保留在用户选定的本机目录。仅在明确选择分享后使用导出文件。简短反馈适合记录实际能力缺口、可复用经验和工具恢复过程。以实际事件和源码为依据继续分析。完整字段与原始来源表见英文使用合同。

配套测试使用合成记录覆盖去重、迟到、并发、跨作用域、损坏、不可写、脱敏和单列指标。回归中的既有业务验收记录应以历史来源导入。
