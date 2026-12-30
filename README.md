# PhoneFlow · ESP32 与 Android 手机自动化

**[M82 原计划接续与同机交接](docs/m82-public-continuation.md)**　小红书和抖音的公开找帖计划中断时保留原待办，恢复后继续筛选、读评论和拟稿。草稿只保存在本机。

**[M81 目标调度、独立私信与多机适配](docs/m81-esp32-integration.md)**　当前本地开发版保留 ESP32 蓝牙键鼠执行。投屏和 ADB 仅用于观察。支持单次目标选择授权平台、读取并拟稿，旧任务按原设备和账号接续。未发布，未合并。

**[M67 无 ADB 接入指南](docs/m67-cast.md)**　双击 PhoneFlow-ESP32.cmd 可分别切换已配对手机。手机授权本地投屏，ESP32 负责实际操作。测试包已构建，尚待真机验收。

**[M66 双机并行与扩展](docs/m66-fleet.md)**　支持多连接的板子可为两台手机分别保持蓝牙连接。每台手机独立接收动作、保留进度和响应人工接管。旧版固件仍按单机运行。

**[M65 本机 Codex 和 ESP32 任务接续](docs/m65-automation.md)**　小红书与抖音可以分别找帖、读评论和拟稿。私信值守需另行授权。换手机时按设备保存校准参数，同一块板上的任务依次执行。

**[M63 换手机与鼠标提速](docs/m63-adaptation.md)**　首次授权和配对后说「适配这台新手机」。自动识别设备、登记独立配置、准备中文输入、测量屏幕和鼠标。只在专用校准页测速。后续任务共用原来的 AI 总控，实际键鼠操作走 ESP32。

**[M57 小红书、抖音连续找帖与独立模型计划](docs/m57-public-agent.md)**　每台手机按平台单独选帖、阅读和拟稿。复用原键鼠业务入口和后台调度，支持自动接续、停止和按篇查看草稿。默认不启用计划，不发送。已完成离线测试，本阶段的实机验收另列。

**[M56 公开找帖、处理意外与本机拟稿](docs/m56-public-review.md)**　AI 在小红书或抖音选作品、读评论和拟回复。ESP32 执行动作，异常处理后接续原待办。此入口不提供发送能力。

**[M55 蓝牙唤醒、鼠标校准、中文输入与重连](docs/m55-hardware.md)**　vivo 已实测从熄屏解锁回到原应用（无密码锁屏）、鼠标自动测量、小红书与抖音中文输入、板子硬复位后重连。vivo 保留本地键盘解码器，输入结束后自动切回原输入法。其他机型独立配置，未做本轮真机测试。

**[M54 让 AI 看图处理意外并接续浏览](docs/m54-visual.md)**　vivo 真机的抖音和小红书各完成了一轮 10 次上滑。中途进入空搜索页后，AI 根据截图决定返回，再完成剩下的 6 次。抖音另遇到一次无文字关闭图标的真实弹窗。连续观察用 `--visual-watch`，常规公开读取只在发生异常时接管。

**[M53 蓝牙键鼠与 AI 弹窗接管](docs/m53-integration.md)**　vivo 测试板已升级到 v3，实测了抖音弹窗处理、小红书和抖音中文搜索与结果读取。当前使用原输入法。微信、外发和长时间值守未做本轮真机验收。[基础设计](docs/m53-hid.md) · [v2 记录](docs/vivo-ble-continuous.md)

**1.1.0.dev7 · M52 历史版本**　统一一机三平台的 AI 托管与决策、独立设备授权/人设、人工优先、微信可见视频抽样及共享异常恢复。M52-K 干净源码 Windows 回归 1270 项（1268 通过、2 项既有环境跳过）；从干净源码包解压重新安装并构建，87项前端、4项站点打包、27组生产构建 Chromium 隔离场景（49次合成写入）通过。新版实机验收中的双实体设备、三平台轮转与在线独立模型尚待完成；默认不启用托管或长期无人值守。公开主分支此前基线为 M38（f094d86）。[安装、升级与回退](docs/m52-agent-orchestrator/16-release-candidate.md) · [开发与验收](docs/roadmap.md) · [实际新增能力](docs/m52-agent-orchestrator/README.md)

以下为历次开发记录，保留历史版本的当时状态，不代表当前验收结果。

**1.1.0.dev6 · M19.14 至 M21.6**　微信客服收件箱、上下文与草稿，独立的小红书和抖音互动入口，已确认业务资料、可替换模型及有限后台值守；已授权正常锁屏恢复、来电避让和待办续跑。新版本仍为开发预览，真实新来信跨屏、多设备、商业模型及两平台发送待对应验收。[使用示例](docs/m19/usage.md) · [验证与边界](docs/m19/progress.md)

**1.1.0.dev5 · M19.10 至 M19.13**　对 Codex 说“用上次的骑行搜索，找本人问过停车问题的评论，每篇最多挑两条，只给选中的写草稿”。能接着前一步的名单做，按要求参考本机记录，去掉重复后汇报。所有草稿留在电脑上。[使用示例](docs/m19/usage.md) · [本版验证和边界](docs/m19/progress.md)

**1.1.0.dev4 · M19.9 预览版**　换人设也能保留简短、口语化的回复习惯。遇到缺少上文的回复，控制台会告诉你。草稿留在电脑上，未发布。[怎么用](docs/m19/usage.md) · [实测范围和待测项](docs/m19/progress.md)

**1.1.0.dev3 · M19.8 A 至 F**　对 Codex 说“用上次搜的‘城市骑行’，挑三条值得回的评论，告诉我为什么选，写好回复先给我看”。助手从电脑上已有的内容开始整理，不会发送。可以一次交代几件事。[第一次怎么用](docs/m19/usage.md) · [本版检查与使用范围](docs/m19/release-m198.md)

**1.1.0.dev2 · M19.7**　[本次发布检查和使用范围](docs/m19/audit.md)。想直接开始，可以先看[怎么让助手整理已有的评论](docs/m19/usage.md)。

**M19 智能任务**　[开发蓝图](docs/m19-m21-blueprint.md) · [使用示例](docs/m19/usage.md) · [接口与存储](docs/m19/contracts.md) · [离线验证与进度](docs/m19/progress.md)。在 Codex 里说明目标，从已保存的作品、评论或指定会话筛选、拟稿。仅在本机处理的任务没有发送权限。M20 本地资料库与 M21 独立后台已实现，商业化及更多设备仍需对应实测。

**电脑控制台**　双击 [17-电脑控制台.vbs](shortcuts/17-电脑控制台.vbs)，连接已设置的手机，首页在“小红书”下点“搜帖子和评论”，填入主题，选择每篇评论条数或“尽量采全”。手机锁屏时按提示解锁，随后会开始任务。[当前使用说明](docs/m17/usage.md) · [界面规则](console/AGENTS.md)

**M18 开发板控制**　[设置按键与只读任务绑定](docs/m18-boards.md)。打开控制台的“按键设置”页，可设置实体按键的任务和切换顺序，查看进度并跳转到同一任务。M18.1 至 M18.4 已通过离线验证，实体联调留到 M18.5。

**M16 跨应用工作流**　[双平台反馈周报、模板与拆分执行](docs/m16-workflows.md)已经可以离线运行。旧版控制台曾提供“小红书和抖音一起查”；新版首页按平台独立选择，仅保留旧模板及历史兼容。离线开发可执行 `python -m phoneflow quick weekly_feedback --param draft=1 --summary`，用合成样本生成 Excel 和本地文字草稿。草稿不会发到微信。

**M15 抖音和双平台调研**　[按兴趣浏览、查博主作品、分析评论和回复](docs/m15-douyin.md)。四个只读模板已接入电脑控制台、Skill 和命令行。单条互动使用独立请求，只做了离线验证。

**M14 小红书评价分析**　[专项调研与导表](docs/m14-feedback.md)已接入电脑控制台、Skill 和命令行。支持按可见热度或时间筛选，限量展开楼中楼，按本地词表筛选负面线索，导出六页 Excel。原有调研仍可独立运行。

**M13 微信会话**　[查找联系人、打开群聊和筛选最近消息](docs/m13-wechat.md)已接入命令行和本机 Skill。双开手机上的英文联系人搜索和打开已验证。群聊、读取和独立授权的草稿、提交、图片与文件仍待联调。

**M17 电脑控制台**　双击 [17-电脑控制台.vbs](shortcuts/17-电脑控制台.vbs)，用现有工作目录查看只读任务。控制台只执行真机任务，离线测试夹具由开发工具单独使用。[操作说明](docs/m17/usage.md) · [设计与审计](docs/m17/design.md) · [成品对照与测试范围](design-qa.md)

**1.1.0.dev1 · M12.1 至 M12.5**　[离线使用、升级与回退](docs/m12-usage.md) · [分阶段测试记录](docs/m12-progress.md) · [后续验收计划](docs/m12-plan.md)。本地开发版已覆盖条件续跑、接续补采、长测报告判读和多设备排队。全量回归、真机和发布另行安排。

**当前重点是功能开发。** [M10.7 记录](docs/m10-progress.md)保留已完成的 300 批快测和 329 批长测样本。8 小时段已主动停止，24 小时段已取消。后续回归和验收另行安排，详见[项目进度](docs/roadmap.md)。

**M11 开发分支**　[定向测试和操作说明](docs/m11-progress.md) · [双平台限量采集示例](examples/bounded-review.yaml)。先用 `python -m phoneflow quick bounded_review --summary --work-dir .local/demo` 跑离线样例。完整回归与版本发布另行记录。

**1.0.0-rc.3 · M10 离线候选版**　[交付与回退](docs/release-m10.md) · [变更记录](CHANGELOG.md) · [完整开发进度](docs/roadmap.md)

PhoneFlow 在电脑上批量执行本地工作流，最后给出任务摘要和报告。支持微信、小红书、抖音，手机操作通过 ADB 完成，ESP32 可以作为实体按键。命令行调研默认使用合成数据。智能任务可由当前 Codex / Dot 会话处理，也可配置独立 API 模型；商业模型真实质量仍待验收，默认不自动发送。

## 第一次运行

进入本候选版的源码目录或解压后的目录，在 Windows PowerShell 执行以下命令。其他系统见[开发环境](docs/development.md)。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m phoneflow --version
.\.venv\Scripts\python.exe -m phoneflow batch --plan examples/batch.json
```

使用 Python 3.12。第一次安装依赖需要包源或本地缓存。示例完全离线，预期 `mode=mock`，6 组完成、5 篇作品、5 条评论。`path` 指向 `outputs/<run_id>/review.xlsx`。今后可直接双击 [12 离线多关键词调研](shortcuts/12-离线多关键词调研.cmd) 或 [16 离线只读压测](shortcuts/16-离线只读压测.cmd)。

## 本次整合

| 使用场景 | 可用入口 |
| --- | --- |
| 多设备分组、设备绑定、归档与恢复 | [M10 离线验收和操作命令](docs/m10-progress.md)、[兼容边界与回退](docs/release-m10.md) |
| 复现长批次、比较耗时和缺口 | [M9.7 只读压测](docs/m97-stress.md)、[定向补采与合并](docs/m9-device-validation.md) |
| 离线查历史、重导表、停止与续跑 | [命令参考](docs/offline-operations.md)、[Skill 和 Windows 快捷方式](docs/entrypoints.md) |
| 手机空闲时保持无线调试通信 | [保活机制](docs/device.md)，控制台手动开启或关闭，后台运行；手机系统主动关闭无线调试时仍需恢复系统开关 |
| 测试中文输入、应用内写入和清空 | [M9.3 输入组件](docs/m93-input.md)、[M9.4 和 M9.5 草稿测试](docs/draft-test.md) |
| 无线端口变化、开发板重新插入 | [M9.6 故障恢复](docs/m96-recovery.md)、[按键入口](docs/entrypoints.md) |
| 升级旧工作目录或复现打包 | [M10 安装、备份与验收](docs/release-m10.md) |

设备操作通过 `--configured`、`--device` 或标注为手机操作的快捷方式显式开启。阅读和调研不附带发布动作。微信消息和平台评论使用独立的 [M5 授权流程](docs/publishing.md)。

## 在测试手机上运行

按下方步骤安装 Python 依赖，按 [真机接入指南](docs/device.md) 在本机配置 ADB 和设备别名。在 PowerShell 中运行以下任一命令。

```powershell
.\.venv\Scripts\python.exe -m phoneflow run examples/device.yaml --device lab
.\.venv\Scripts\python.exe -m phoneflow run examples/wechat.yaml --device lab
.\.venv\Scripts\python.exe -m phoneflow run examples/douyin-browse.yaml --device lab --param count=3
.\.venv\Scripts\python.exe -m phoneflow run examples/douyin-review.yaml --device lab --param keyword=城市骑行
.\.venv\Scripts\python.exe -m phoneflow run examples/joint-review.yaml --device lab --param keyword=城市骑行
.\.venv\Scripts\python.exe -m phoneflow run examples/xhs-search.yaml --device lab --param keyword=城市骑行
.\.venv\Scripts\python.exe -m phoneflow run examples/xhs-review.yaml --device lab --param keyword=城市骑行 --param posts=5
```

本节命令会访问真实设备。最后一条默认读取前 4 屏搜索结果、每篇最多 2 屏评论。结果按可见点赞数排序。`html` 指向本地阅读版，`path` 指向 JSON。调研不附带点赞、关注、发言。手机应保持解锁，双开微信需按该机设置选择方式。

## 一个任务如何执行

以 [城市骑行调研](examples/review.yaml) 为例。浏览一批抖音作品，筛出与主题有关的内容。在小红书选出可见点赞数较高的五篇笔记。两边分别读评论，最后按来源、作品和评论编号去重。八条原始记录得到七条唯一评论，模拟一篇笔记连续出错时仍可保留六条。

- 日常直接执行，不逐步验页、轮询回执或调用模型。失败后只纠偏一轮，仍失败则跳过并保留进度。
- 平台之间通过命名动作和统一数据交接。单台手机按任务排队。页面细节保留在各自适配器中。
- 调研独立于消息与评论发布。提交状态不明时不重发。项目规则见 [AGENTS.md](AGENTS.md)。

## 开发与验收

`.\.venv\Scripts\python.exe tools/check_release.py` 在临时目录测试批次、补采、去重和备份。完整回归见[测试计划](docs/testing.md)。运行 `.\.venv\Scripts\python.exe -m phoneflow run examples/review.yaml` 可复现上面的七条记录。进度和快照保存在工作目录的 `.local/runs.sqlite3`，中断后可按原编号[续跑](docs/integrations.md)。

### 复现故障

```powershell
.\.venv\Scripts\python.exe -m phoneflow run examples/review.yaml --faults examples/fixtures/faults.json
```

这次有一项第二次读取成功，另一项跳过。预期 `status=partial`，`recovered=1`，`skipped=1`，`rows=6`，退出码 2。其余测试见 [验收计划](docs/testing.md)。

## 文档导航

| 开发时需要了解的内容 | 入口 |
| --- | --- |
| 设计全貌、目标、优先级 | [方案](手机自动化方案.md) · [需求与验收](docs/requirements.md) · [进度与任务](docs/roadmap.md) |
| 批次、历史、缺口、重新导表、统计 | [离线操作](docs/offline-operations.md) · [升级和回退](docs/release-m98.md) |
| 模块边界、新平台、新动作 | [架构图与技术决策](docs/architecture.md) · [适配器手册](docs/adapters.md) · [动作目录](contracts/actions.json) |
| 组合流程、数据结构、断点 | [工作流 v1](docs/workflows.md) · [恢复策略](docs/recovery.md) · [SQLite 表结构](contracts/store-v1.sql) |
| 命令、Skill、串口及外部 AI | [接入协议](docs/integrations.md) · [按键事件](examples/serial-events.json) · [成稿事件](examples/reply-events.json) |
| 本地开发和交付 | [环境](docs/development.md) · [配置模板](config/local.example.toml) · [测试计划](docs/testing.md) · [排障](docs/operations.md) |
| 贡献与数据处理 | [贡献说明](CONTRIBUTING.md) · [隐私边界](SECURITY.md) · [基本开发规则](AGENTS.md) |

## 硬件实验

[check.ps1](check.ps1) 会短暂访问串口及在线设备。[test_wechat_trigger.py](test_wechat_trigger.py) 会在 ESP32-S3 上运行临时内存程序、请求打开微信并尝试复位。它们独立于离线开发，使用前请读 [实验说明](docs/operations.md)。请勿把真实设备信息、消息、用户资料、截图或导出文件提交到公开仓库。
