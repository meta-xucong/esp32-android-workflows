# PhoneFlow · ESP32 与 Android 手机自动化

**1.0.0-rc.2 · M9.8 集成候选版**　[交付与回退](docs/release-m98.md) · [变更记录](CHANGELOG.md) · [完整开发进度](docs/roadmap.md)

PhoneFlow 在电脑上批量执行本地工作流，最后给出任务摘要和报告。支持微信、小红书、抖音，手机操作通过 ADB 完成，ESP32 可以作为实体按键。默认使用合成数据。AI 自动回复暂停接入。

## 第一次运行

本候选版在 `release/m9.8` 分支。下载源码包后进入解压目录，从创建虚拟环境开始。使用 Git 的 Windows 用户可在 PowerShell 直接执行以下命令。其他系统见[开发环境](docs/development.md)。

```powershell
git clone --branch release/m9.8 --single-branch https://github.com/meta-xucong/esp32-android-workflows.git phoneflow-m98
Set-Location phoneflow-m98
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m phoneflow --version
.\.venv\Scripts\python.exe -m phoneflow batch --plan examples/batch.json
```

使用 Python 3.12。第一次安装依赖需要包源或本地缓存。示例完全离线，预期 `mode=mock`，6 组完成、5 篇作品、5 条评论。`path` 指向 `outputs/<run_id>/review.xlsx`。今后可直接双击 [12 离线多关键词调研](shortcuts/12-离线多关键词调研.cmd) 或 [16 离线只读压测](shortcuts/16-离线只读压测.cmd)。

## 本次整合

| 使用场景 | 可用入口 |
| --- | --- |
| 复现长批次、比较耗时和缺口 | [M9.7 只读压测](docs/m97-stress.md)、[定向补采与合并](docs/m9-device-validation.md) |
| 离线查历史、重导表、停止与续跑 | [命令参考](docs/offline-operations.md)、[Skill 和 Windows 快捷方式](docs/entrypoints.md) |
| 手机空闲时保持无线调试通信 | [M9.2 限时保活](docs/device.md)，仅在显式启动时运行 |
| 测试中文输入、应用内写入和清空 | [M9.3 输入组件](docs/m93-input.md)、[M9.4 和 M9.5 草稿测试](docs/draft-test.md) |
| 无线端口变化、开发板重新插入 | [M9.6 故障恢复](docs/m96-recovery.md)、[按键入口](docs/entrypoints.md) |
| 升级旧工作目录或复现打包 | [M9.8 安装、备份与验收](docs/release-m98.md) |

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
