# PhoneFlow 1.0.0-rc.1 候选版

本页保留 M8 交付时的步骤与测试范围。当前候选版请使用 [M9.8 交付指南](release-m98.md)。

本候选版在 `feat/m8-offline-workflows` 上交付，供离线使用和合并审查。以 M7 的 `9973673` 为升级基线。准备候选版时 GitHub 默认分支 `main` 仍在 M1 的 `2117215`，包含较早的离线工作流。要使用 M8，请明确选择候选分支。尚未合并默认分支或发布正式版本。

## 在新目录试用

在 PowerShell 中执行以下命令。已有源码包可直接解压并在项目根目录从创建虚拟环境开始。采用 Python 3.12，依赖 [PyYAML 和 openpyxl](../requirements.txt)。第一次安装依赖需要可用的包源或本地缓存。运行示例不需要手机、开发板、ADB、账号或外部 AI。

```powershell
git clone --branch feat/m8-offline-workflows --single-branch https://github.com/meta-xucong/esp32-android-workflows.git phoneflow-rc
Set-Location phoneflow-rc
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m phoneflow batch --plan examples/batch.json
.\.venv\Scripts\python.exe -m phoneflow stats
```

示例应返回 `mode=mock`、`parts_completed=6`、`part_count=6`、`posts=5`、`comments=5` 和报告路径。工作簿包含 15 行关键词与作品的命中关系。相同作品只统计一次。此数据完全虚构。使用说明见 [M8 操作指南](offline-operations.md)。旧版快捷方式保持不变。需要新技能时在原项目目录执行 `python tools/install_skill.py`，同名技能归属其他目录时安装器会保留旧目录。

## 相比 M7 的变化

| 阶段 | 交付 | 恢复办法 |
| --- | --- | --- |
| M8.1 | 出错时隔离循环项和子流程 | 恢复未完成步骤，明确跳过的项保留原因 |
| M8.2 | 历史筛选、独立重导 JSON、HTML、Excel | 报表损坏或被占用时运行 `export RUN_ID` 生成副本 |
| M8.3 | 评论去重、缺口原因、来源标记 | 用 `gaps RUN_ID` 导出缺口，指定本地增量重建副本 |
| M8.4 | 多关键词跨平台组合和按项控制 | 批次暂停后可指定 `--part` 接续，原始命中关系单独保存 |
| M8.5 | 技能和快捷方式、运行统计、无线恢复模拟 | 原编号查询耗时与设备调用。无法唯一恢复时保存进度 |

## 升级、备份与回退

1. 先保留原目录和原固件备份。若要复用旧进度，等活动任务退出，保留 `config/local.toml`、`outputs/` 和数据库快照。在原项目根目录用下面的脚本为已有库创建独立副本。SQLite 的备份接口会纳入已提交的 WAL 内容。示例使用新文件名，原库以只读方式打开。
2. 在独立目录验证副本后再选择是否沿用原工作目录。新版本首次打开会在 v1 数据库按需创建 [batch_parts 和 run_stats](../contracts/control-v1.sql)。原任务、已提交标识与回复事件保留。旧任务未记录的统计不会补造。设备配置无需修改。可选的无线恢复字段见 [设备说明](device.md)。
3. 需要回退时保留升级后的整个工作目录，在另一个目录检出 `9973673`，使用对应的配置、结果目录和升级前的备份作为 `.local/runs.sqlite3`。只在干净目录中恢复，不与其他版本的 WAL 文件混用。先读取旧任务摘要。旧版本不能续跑 M8 批次。快照之后产生的提交记录只在新库中，切勿从旧快照重发。
4. 仓库不收录设备映射、手机原始资料、数据库、固件备份或生成的用户报告。仅在本机保留私有副本。M8 未更换固件。

```powershell
@'
from contextlib import closing
from datetime import datetime
from pathlib import Path
import sqlite3

source = Path(".local/runs.sqlite3").resolve()
folder = source.parent / "state-backups"
folder.mkdir(exist_ok=True)
target = folder / ("before-m8-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".sqlite3")
with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as old:
    with closing(sqlite3.connect(target)) as backup:
        old.backup(backup)
        assert backup.execute("PRAGMA integrity_check").fetchone() == ("ok",)
print(target)
'@ | .\.venv\Scripts\python.exe -
```

## 验收范围

按 [T11 至 T15](testing.md) 运行离线回归。曾在独立目录用 M7 生成 4 条合成记录，备份后由 M8 打开、重导，再用 M7 读取恢复的副本，记录数和原状态保持一致。正常纯浏览只下发业务动作，失败后仅纠偏一轮。统计不增加手机访问。

无线端口变化和串口拔线均使用合成响应。多关键词调研的真实耗时、跨机型差异及远端定向补采仍待实机测试。补采合并只接收本地文件。没有接入 AI 自动回复服务，没有安排真实发送或评论。正式发布前应单独审阅从 M1 到候选版的完整变更。
