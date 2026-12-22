# 开发环境与第一次运行

推荐从 Python 3.12 和一个空目录开始。项目本身用相对路径，电脑不需要接入手机或开发板就能检查设计材料。依赖固定在 [requirements.txt](../requirements.txt)。

## Windows / PowerShell

```powershell
git clone --branch release/m9.8 --single-branch https://github.com/meta-xucong/esp32-android-workflows.git phoneflow-m98
Set-Location phoneflow-m98
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe tools/check_materials.py
.\.venv\Scripts\python.exe tools/check_release.py
```

## macOS / Linux 离线开发

```bash
git clone --branch release/m9.8 --single-branch https://github.com/meta-xucong/esp32-android-workflows.git phoneflow-m98
cd phoneflow-m98
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python tools/check_materials.py
.venv/bin/python tools/check_release.py
```

其他文档中的 `python` 表示当前虚拟环境的解释器。可以激活环境，也可以像上文一样写出完整路径。材料检查将读取相对链接、动作目录、样例、配置和 SQL，在内存中创建临时数据库。它不会执行手机操作。

下载 M9.8 源码包后可直接在解压目录从创建虚拟环境开始。`python -m phoneflow --version` 应显示 `PhoneFlow 1.0.0-rc.2`。需要在无网络环境安装、备份进度或回退时，按[交付说明](release-m98.md)操作。

## 本地设置

用 `Copy-Item -LiteralPath config/local.example.toml -Destination config/local.toml` 创建个人配置。已有配置时直接编辑。模板描述的是设备版参数，离线样例不需要配置。设备别名用于选择手机，序列号仅写在本地。常用参数见 [模板](../config/local.example.toml)。

| 路径 | 用途 |
| --- | --- |
| `contracts/` | 机器可读的动作目录和本地存储结构 |
| `examples/` | 不含真实用户信息的工作流、合成数据和事件样例 |
| `docs/` | 需求、模块、接口、测试和发布资料 |
| `tools/` | 仅用于开发的离线工具 |
| `phoneflow/` | 命令行、调度、离线装配、应用适配器与进度存储 |
| `tests/` | 使用独立临时目录的自动化测试 |
| `.local/` | 设备本地进度和临时状态，不提交 |
| `outputs/` | 本地导出，不提交 |

## 修改第一个工作流

把 [示例](../examples/review.yaml) 复制到本机的 `.local/`，把 `posts` 从 5 改成 2，保留 `sort: likes`。在根目录运行 `python -m phoneflow run .local/review.yaml`。按点赞数取到的两篇笔记中，一篇有一条评论，另一篇为空。加上三个抖音样本评论，报告会有四条。查看 [调度器](../phoneflow/runner.py) 和 [测试用例](../tests/test_offline.py) 可以了解条数上限、空结果和纠偏如何组合。

每次改动后运行 `python -m unittest discover -s tests -v`。命令行、示例和完整开发回归分开运行。设备层按 [基本规则](../AGENTS.md) 开发。

## 设备开发另行准备

真机阶段按 [Android 官方 ADB 指南](https://developer.android.com/tools/adb) 安装 Platform Tools，机主在手机上授权调试。使用无线调试时区分配对端口与连接端口。账号或手机不可用不妨碍离线开发。串口实验另见 [排障手册](operations.md)。
