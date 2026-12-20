# M9.8 · PhoneFlow 1.0.0-rc.2 交付指南

本候选版整合 [M9.2 至 M9.7 的功能和文档](../CHANGELOG.md)。使用 `release/m9.8` 分支。默认分支与正式版本的合并、发布另行安排。首次使用先跑离线示例，无需手机、ESP32、ADB、平台账号或模型服务。

## 取得源码

- Git 用户可在新目录执行下方命令。已有项目保留原目录，特别是配置、数据库、导出与固件备份。
- 在 [GitHub Actions](https://github.com/meta-xucong/esp32-android-workflows/actions/workflows/offline.yml) 选择对应提交成功的 `Offline` 运行。集成分支的两项作业各提供源码 ZIP 和同名 `.sha256` 文件。下载后先解开外层压缩包，再校验内层源码包。工作流将产物保留 30 天。
- GitHub 自动生成的分支归档和本工具生成的源码包采用不同的打包格式。校验文件只用于同时生成的同名 ZIP。无需下载运行时数据库、旧报告或其他用户的设备配置。

```powershell
git clone --branch release/m9.8 --single-branch https://github.com/meta-xucong/esp32-android-workflows.git phoneflow-m98
Set-Location phoneflow-m98
```

## 安装与一次验收

推荐 Python 3.12。以下命令在源码根目录执行，Linux 环境见[开发指南](development.md)。Windows 用户可直接运行虚拟环境里的解释器，无需改变 PowerShell 执行策略。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m phoneflow --version
.\.venv\Scripts\python.exe tools/check_release.py
```

最后一条命令只在临时目录中运行。它先完成 6 个组合，再模拟局部超时和一次未读作品。定向补采后把相同增量导入两次，得到 71 条唯一评论、0 个缺口，检查工作簿、零设备调用、零提交记录和进度备份。原任务会保留部分完成状态。全程不读取本机真实任务库。需要保留演示结果时可另行执行下方命令。

```powershell
.\.venv\Scripts\python.exe -m phoneflow batch --plan examples/batch.json --work-dir .local/demo
.\.venv\Scripts\python.exe -m phoneflow stress --work-dir .local/demo
```

离线批次预期 5 篇作品、5 条评论。压测默认 16 组，24 篇唯一作品、1,200 条唯一评论。`path` 指向工作簿，`stress.path` 指向统计。其他操作见[压测说明](m97-stress.md)。用非默认工作目录时，查询、续跑和导出需沿用相同的 `--work-dir`。

### 无网络安装

先在操作系统、CPU 架构、Python 版本与目标电脑一致的环境中准备依赖。将生成的 `wheelhouse` 文件夹单独带到目标电脑。Windows 与 Linux 的 PyYAML 安装包不同。在目标电脑创建虚拟环境后执行第二条命令。

```powershell
python -m pip download --only-binary=:all: -r requirements.txt --dest wheelhouse
.\.venv\Scripts\python.exe -m pip install --no-index --find-links wheelhouse -r requirements.txt
```

### 选装功能

| 目标 | 另需准备 |
| --- | --- |
| 本地开发与离线回归 | 核心依赖见 [requirements.txt](../requirements.txt)。完整测试需 JDK 17 和支持 C++11 的主机编译器。缺少工具时要记录跳过项 |
| 重新安装 Skill | 从选定目录运行 `python tools/install_skill.py`。另一个项目目录已占用同名 Skill 时安装器会退出，详见[入口指南](entrypoints.md) |
| 串口与可选 OCR | 分别安装 [串口依赖](../requirements-serial.txt) 和 [Windows OCR 依赖](../requirements-windows-ocr.txt)。不需要更新 M6 固件 |
| 中文输入、独立草稿测试 | 按[构建说明](m93-input.md)用本机 JDK、SDK 桩和 D8 重新构建辅助组件。旧版组件可能没有清空草稿所需的方法 |
| 无线调试与串口恢复 | 先阅读[配置指南](device.md)和[恢复说明](m96-recovery.md)。仅在使用对应功能时填写本机配置 |

## 旧工作目录升级与回退

1. 等原有任务退出，记录当前目录与版本。在旧版目录运行 `python -m phoneflow status --active` 可查看活动任务。独立保活和串口监听需要在各自终端结束。保留原来的 `config/local.toml`、`outputs/`、`.local/` 和固件备份。
2. 从新版本源码根目录运行下方命令。将变量换成原工作目录的实际路径。工具用只读连接打开现有 SQLite 数据库，包含已提交但尚在 WAL 的数据。备份仅含数据库，不复制设备设置和工作簿。未运行过任务、没有数据库时可跳过此步。
3. 在独立目录里试读备份。首次打开会按 v1 结构补齐缺少的表。先查询历史并重新导出一个已完成的调研样本，再选择是否沿用旧工作目录。新工作目录不存在旧报表路径时，按编号重导一份。不要在试验副本上执行真实发送或恢复真实设备任务。

```powershell
$old = 'D:\PhoneFlow-previous'
$python = '.\.venv\Scripts\python.exe'
$snapshot = & $python -X utf8 tools/backup_state.py --work-dir $old
if ($LASTEXITCODE -ne 0) { throw '备份失败，原目录保持不变' }
$trial = Join-Path '.local' ('upgrade-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path "$trial\.local" -Force | Out-Null
Copy-Item -LiteralPath $snapshot -Destination "$trial\.local\runs.sqlite3"
& $python -m phoneflow history --work-dir $trial
& $python -m phoneflow export --latest --work-dir $trial
```

**回退**时退出新版本并保留整套新数据。优先回到未改动的旧目录。需要恢复时，在另一空目录放回对应版本与配置，把升级前的备份复制成 `.local/runs.sqlite3`。旧库不混用新库的 WAL 或 SHM。先核对历史和导出，备份时点之后的提交标识仍在新库中，不能用旧快照重发。旧版本不支持的新动作和统计，留在对应的新版本中处理。

## 打包与复测

在已提交改动的 Git 检出中执行下方命令。下载的源码包没有 Git 元数据，可直接执行前三条命令。

```powershell
python tools/check_materials.py
python -m unittest discover -s tests -v
python tools/check_release.py
python tools/build_release.py
```

打包工具只使用当前提交里的文件，保留中文路径和 Windows 启动脚本换行，按提交时间固定压缩包时间戳。源码包解压后还要再次通过材料检查与离线验收，才写入 `dist/`。文件名包含版本和提交前 12 位，ZIP 注释保存完整提交号。用 `Get-FileHash -Algorithm SHA256 路径` 核对同名校验文件。Linux 可在产物目录执行 `sha256sum -c phoneflow-*.zip.sha256`。

## 验收范围

- Windows 和 Ubuntu 的 Python 3.12 环境均完成 207 项离线测试。测试包括 Java 草稿清空逻辑与 C++ 实体按钮逻辑的主机模拟。两个环境独立构建的同一提交压缩包逐字节一致。
- 以 M8 `d8f436b`、M9 首轮 `b6680ef` 和 M9.7 `9f6354a` 创建包含已完成任务、中断批次与模拟提交标识的 v1 样本。用备份在候选版中重导并续跑，在旧版恢复另一份副本，原状态和提交标识均保留。
- M9.8 只做离线开发。之前的真机观察见[草稿](draft-test.md)、[恢复](m96-recovery.md)和[长批次](m97-stress.md)。其中一篇小红书笔记仍未取得可见文字，直播标识只用合成样本测试。其他手机和应用版本需要另测。AI 自动回复保持暂停。
