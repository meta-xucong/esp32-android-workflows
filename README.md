# ESP32 · Android 手机自动化

把一次手机操作请求交给电脑，在本地连续执行，最后返回一条摘要和结果文件。目标平台为微信、小红书和抖音。手机操作通过 ADB 实现，ESP32 可以作为独立的实体按键入口。外部 AI 只负责提供成稿。

**当前阶段为 M0 工程准备。** 已提供设计、协议、合成样例和开发工具。正式运行器、设备适配器及 Skill 仍在计划中。根目录的两个硬件实验只供手动联调。各阶段的可用范围见 [开发进度](docs/roadmap.md)。

## 一个任务如何执行

以 [城市骑行调研](examples/review.yaml) 为例。浏览一批抖音作品，筛出与主题有关的内容。在小红书选出可见点赞数较高的五篇笔记。两边分别读评论，最后按来源、作品和评论编号去重。样例使用虚构数据，正常得到六条，模拟一个作品连续出错时仍可保留五条。

- 日常直接执行，不逐步验页、轮询回执或调用模型。失败后只纠偏一轮，仍失败则跳过并保留进度。
- 平台之间通过命名动作和统一数据交接。单台手机按任务排队。页面细节保留在各自适配器中。
- 调研独立于消息与评论发布。提交状态不明时不重发。项目规则见 [AGENTS.md](AGENTS.md)。

## 开发起步

在克隆后的仓库根目录，使用 Windows PowerShell 和 Python 3.12 运行以下命令。其他系统见 [开发环境](docs/development.md)。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe tools/check_materials.py
```

材料检查只读取项目样例、协议和文档链接，不连接手机、串口或 AI 服务。个人配置、运行进度和导出结果分别留在 `config/local.toml`、`.local/` 和 `outputs/`。

## 文档导航

| 开发时需要了解的内容 | 入口 |
| --- | --- |
| 设计全貌、目标、优先级 | [方案](手机自动化方案.md) · [需求与验收](docs/requirements.md) · [进度与任务](docs/roadmap.md) |
| 模块边界、新平台、新动作 | [架构图与技术决策](docs/architecture.md) · [适配器手册](docs/adapters.md) · [动作目录](contracts/actions.json) |
| 组合流程、数据结构、断点 | [工作流 v1](docs/workflows.md) · [恢复策略](docs/recovery.md) · [SQLite 表结构](contracts/store-v1.sql) |
| 命令、Skill、串口及外部 AI | [接入协议](docs/integrations.md) · [按键事件](examples/serial-events.json) · [成稿事件](examples/reply-events.json) |
| 本地开发和交付 | [环境](docs/development.md) · [配置模板](config/local.example.toml) · [测试计划](docs/testing.md) · [排障](docs/operations.md) |
| 贡献与数据处理 | [贡献说明](CONTRIBUTING.md) · [隐私边界](SECURITY.md) · [基本开发规则](AGENTS.md) |

## 硬件实验

[check.ps1](check.ps1) 会短暂访问串口及在线设备。[test_wechat_trigger.py](test_wechat_trigger.py) 会在 ESP32-S3 上运行临时内存程序、请求打开微信并尝试复位。它们独立于离线开发，使用前请读 [实验说明](docs/operations.md)。请勿把真实设备信息、消息、用户资料、截图或导出文件提交到公开仓库。
