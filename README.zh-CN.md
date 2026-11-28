# Agent Work Environment

AWE 为 Windows 工程研发工作区提供简短的本机工具配方、版本绑定、任务状态和使用证据。Agent 选择动作，原 Provider 直接执行并持有原请求与结果。本地日志在任务收尾或对账时按显式证据增量采集。

[English](README.md) · [工程入口](public/AGENT-ENTRY.md) · [日志合同](docs/Usage-Feedback.md) · [许可证与外供依赖](THIRD_PARTY_NOTICES.md)

## 安装与首次使用

从正式来源准备 Windows 环境中的 Python 3.11 或更新版本、Node.js 24 LTS 和 PowerShell 7。打开 PowerShell 7，进入解包后的源码目录。选择两个不同且尚不存在的本机目录，父目录需要已存在。

~~~powershell
$install = Join-Path $env:LOCALAPPDATA 'AWE-example'
$state = Join-Path $env:LOCALAPPDATA 'AWE-example-tasks'
$node = (Get-Command node.exe).Source
$python = (Get-Command python.exe).Source
python -B deploy/portable.py --root $install install --state-root $state --node $node --python $python
$awe = Join-Path $install 'awe.ps1'
& $awe env
& $awe list
~~~

基础版包含本机保真文件工具。准备一个 UTF-8 JSON 请求文件，记录 goal 与 authorization_ref，然后在现有业务目录下运行 task prepare --from <文件> --business-root <绝对路径>，从返回的 data.paths.context 取得 task.json。后续使用 task show --task <task.json> 接续。原工作根、版本、安装身份和绑定摘要由任务固定。

resolve files.exact --task <task.json> 返回 executable、argv_prefix、cwd 与 environment。直接调用原程序，再按文件工具的 copy <原件> --output <新文件> 等合同追加参数。CLI 示例见 [英文快速开始](README.md)。

## 工程接入与维护

将 [短 Skill 示例](public/skill/SKILL.md) 放入该工程的 .agents/skills，按工程登记稳定入口绝对路径。每个工作区独立接入。用户可选择直接调用已知精确路径。

portable.py status --verify 给出安装 ID、默认指针及清单摘要。stage 准备新版本，switch 与 rollback 按实际前像及选定版本清单摘要校验。disable 撤回该安装的默认选择。活动任务和未知效果仍持有原绑定与 Provider ID。切换步骤见 [版本维护示例](README.md)。

## 使用反馈

任务收尾使用已安装版本中的 usage/awe_usage.py。给出范围内的原回包或 JSONL。collect 记录实际观察，report 输出结构统计，feedback 追加任务级短反馈，export 导出本地汇总。可用 JSON 与 Markdown。覆盖不足与未知数字明确保留。向公开问题提交前先检查汇总内容。具体数据与边界见 [日志合同](docs/Usage-Feedback.md)。

## 平台和证据范围

公开源码可从不同的 Windows 工程路径重建。基础测试覆盖部署、发现、保真文件、版本切换、原任务接续和日志。固定 Windows UIA 与原生 Web Provider 的联动有同一 Windows 主机实测依据，公开安装从各自来源取得组件并按 [绑定示例](public/providers.example.json) 明确注册。

显式 MXC 下的普通 Codex 文件和材料任务有受测证据。嵌套默认 Registered Core 与 MXC 内新起 Chromium 的完整链路仍待针对实际宿主验证。原生 Web 直达与 MXC 内链路各自取证。首发兼容范围以实际验证环境为准。

Windows CI 运行 python -B tests/public_smoke.py。发行档含精确源码和外部校验清单。请参阅 [贡献指南](CONTRIBUTING.md) 和 [变更说明](CHANGELOG.md)。
