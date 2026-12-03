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

## 给采用率建立分母

发起任务时用已有工单或交接 ID 登记实际接单，选择其它工具的任务也记入同一批次。收尾核原回执后追加已使用 `used`、确认未使用 `not-used` 或未知 `unknown`。已判断的使用状态及独立核验结果需给出原件，登记表仅保存原件摘要。只读了 Skill、只解析到配方、回执缺失等情况，保留为未知。详细调用及计量仍通过原 `collect` 命令采集。

~~~powershell
python -B usage/awe_usage.py --state-root $state task-start --project engineering --id $taskId
python -B usage/awe_usage.py --state-root $state task-close --project engineering --id $taskId --usage used --verification verified --evidence $reviewReceipt
python -B usage/awe_usage.py --state-root $state task-report --project engineering --format markdown
~~~

同一个任务一直使用同一项目、ID 和来源。重复登记或补收同一后像仅计一次，迟到证据追加，冲突保留为未知。任务表在 `usage/tasks/`，任务 ID 只保存为作用域内摘要。报告默认选真实来源，可用 `--from`、`--to` 按登记时间选批次。采用率以已登记任务为分母，给出确定使用至未知均可能使用的区间和可判定覆盖率。空批次或损坏记录保留未知。公开汇总的口径沿用现有日志导出。两项复验方法见[项目示例](USE01-Recipes.md)。
