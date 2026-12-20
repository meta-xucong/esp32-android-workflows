# ESP32 · Android 手机自动化

把一次手机操作请求交给电脑，在本地连续执行，最后返回一条摘要和结果文件。目标平台为微信、小红书和抖音。手机操作通过 ADB 实现，ESP32 可以作为独立的实体按键入口。

**M9.7 新增[双平台只读压力测试](docs/m97-stress.md)。** 运行 `python -m phoneflow stress --work-dir .local/m97-demo` 即可离线复现多关键词采集、跨屏去重和分组统计。加 `--inject-faults` 可测试局部超时与补采。该入口不提供消息、草稿或发布动作。

**M9.6 已实测[无线端口变化后的任务接续与 ESP32 热插拔](docs/m96-recovery.md)。** 原手机重新上线后按原任务编号继续。按键监听可在同一开发板插回后恢复。两小时保活独立运行，477 次设备采样均在线。

**M9.5 已在小红书与抖音的普通评论框和指定回复框完成[中文草稿实测](docs/draft-test.md)。** 每个输入框各两次写入、读回、清空，未发布。M9.4 的 `draft-test` 独立于发布流程。升级后先重建输入组件。

**M9.3 中文输入已完成系统搜索框实测。** 在一台 Android 15 手机上支持中文、标点、中英混排和单个表情。运行 `python -m phoneflow input-test --configured` 可独立复测，不会发布内容。详见 [M9.3 构建与测试](docs/m93-input.md)。

**M9 第一轮只读真机联调已完成。** 新增 `recollect`，可以按原任务中保存的作品引用补采。已实测 ESP32 长按停止、断线恢复、批次按项续跑和双平台合并。详见 [M9 操作与实测](docs/m9-device-validation.md)。

**M8 支持多关键词调研、中断接续和重新导表。** 安装依赖后，双击 [12 离线多关键词调研](shortcuts/12-离线多关键词调研.cmd) 或运行 `python -m phoneflow batch --plan examples/batch.json`。合成数据演示覆盖三个关键词和两个平台，Excel 中保留每个关键词与作品的关联。详见 [M8 使用指南](docs/offline-operations.md) 和 [候选版说明](docs/release-m8.md)。

**AI 自动回复暂缓。** M7 的[本地事件接口](docs/replies.md)保留兼容性测试。程序未接入模型，真机回复默认关闭。

**M6 已接入本地 Skill、Windows 快捷方式和 ESP32 串口事件。** 在一块 ESP32-S3 N16R8 和一台 Android 手机上实测了按键启动、长按停止、再次启动及双平台导表。双击[离线演示](shortcuts/00-离线演示.cmd)可用合成数据生成 Excel。也可以在项目虚拟环境运行 `python tools/install_skill.py` 安装技能。入口与按键使用方法见 [M6 指南](docs/entrypoints.md)。

普通命令默认离线。`--configured`、`--device` 或标注为手机操作的快捷方式会使用本机 ADB 配置。消息和评论需要单独的 [M5 本地请求](docs/publishing.md)。微信分享和数字短评已有真机提交记录，指定回复只在真机上测试到清空草稿。各阶段范围见[开发计划](docs/roadmap.md)。

## 一次命令导出两平台样本

按下方开发起步安装或更新依赖。先用虚构数据运行 [联合样例](examples/joint-review.yaml)。

```powershell
.\.venv\Scripts\python.exe -m phoneflow run examples/joint-review.yaml --param posts=5
```

`path` 指向本地工作簿，包含采集概览、作品明细和评论原文。`by_platform` 给出各来源的实际采样数。真实操作请先阅读 [真机指南](docs/device.md) 和 [抖音、组合与 Excel 说明](docs/research.md)。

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

## 开发起步

在克隆后的仓库根目录，使用 Windows PowerShell 和 Python 3.12 运行以下命令。其他系统见 [开发环境](docs/development.md)。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m phoneflow run examples/review.yaml
```

执行一次只打印一行摘要。`path` 指向 `outputs/<run_id>/review.json`。中断后按原编号 [续跑](docs/integrations.md)。进度和快照保存在 `.local/runs.sqlite3`。离线版不读取个人设备设置，不连接手机、串口或 AI 服务。

### 复现故障

```powershell
.\.venv\Scripts\python.exe -m phoneflow run examples/review.yaml --faults examples/fixtures/faults.json
```

这次有一项第二次读取成功，另一项跳过。预期 `status=partial`，`recovered=1`，`skipped=1`，`rows=6`，退出码 2。其余测试见 [验收计划](docs/testing.md)。

## 文档导航

| 开发时需要了解的内容 | 入口 |
| --- | --- |
| 设计全貌、目标、优先级 | [方案](手机自动化方案.md) · [需求与验收](docs/requirements.md) · [进度与任务](docs/roadmap.md) |
| 批次、历史、缺口、重新导表、统计 | [离线操作](docs/offline-operations.md) · [升级和回退](docs/release-m8.md) |
| 模块边界、新平台、新动作 | [架构图与技术决策](docs/architecture.md) · [适配器手册](docs/adapters.md) · [动作目录](contracts/actions.json) |
| 组合流程、数据结构、断点 | [工作流 v1](docs/workflows.md) · [恢复策略](docs/recovery.md) · [SQLite 表结构](contracts/store-v1.sql) |
| 命令、Skill、串口及外部 AI | [接入协议](docs/integrations.md) · [按键事件](examples/serial-events.json) · [成稿事件](examples/reply-events.json) |
| 本地开发和交付 | [环境](docs/development.md) · [配置模板](config/local.example.toml) · [测试计划](docs/testing.md) · [排障](docs/operations.md) |
| 贡献与数据处理 | [贡献说明](CONTRIBUTING.md) · [隐私边界](SECURITY.md) · [基本开发规则](AGENTS.md) |

## 硬件实验

[check.ps1](check.ps1) 会短暂访问串口及在线设备。[test_wechat_trigger.py](test_wechat_trigger.py) 会在 ESP32-S3 上运行临时内存程序、请求打开微信并尝试复位。它们独立于离线开发，使用前请读 [实验说明](docs/operations.md)。请勿把真实设备信息、消息、用户资料、截图或导出文件提交到公开仓库。
