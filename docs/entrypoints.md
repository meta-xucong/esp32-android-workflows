# 手机自动化入口

Skill、Windows 快捷方式、命令行和 ESP32 共用[任务入口](../phoneflow/entry.py)。日常可以直接说目标，脚本在本机连续执行。电脑需要运行项目环境。常规命令不依赖开发板，也不启动后台监听。

## 直接使用

[M19 智能任务](m19/usage.md)复用已完成的报告。通过 Codex 说明要求，或使用 `python -m phoneflow assistant capabilities` 查看能力目录。分批筛选、拟稿和回看走[本机协议](m19/contracts.md)，不占用手机，不向 ESP32 提供发送动作。

[M13 微信会话](m13-wechat.md)提供命令行和 Skill 入口。搜索、打开和读取最近消息可分开调用，默认不映射到快捷方式、ESP32、控制台或多设备计划。

先按[开发环境](development.md)建立虚拟环境，真机还需要[配置设备](device.md)。在 Windows 上可打开[快捷操作目录](../shortcuts)，双击相应文件。

| 快捷方式 | 行为 |
| --- | --- |
| 00 离线演示 | 用合成数据生成双平台 Excel，不连接手机 |
| 01 打开主微信 | 按本机配置打开主实例 |
| 02 限量浏览抖音 | 默认浏览 5 个位置，不读标题 |
| 03 至 05 调研 | 分别是小红书、抖音、双平台，关键词和数量来自电脑上的预设 |
| 06 至 08 任务管理 | 查看进行中的任务、停止唯一活动任务、查看最近一次结果 |
| 09 监听开发板 | 仅监听 5 分钟。收到映射的按键事件才运行真机预设 |
| [10 历史任务](../shortcuts/10-历史任务.cmd) | 按创建时间显示最近 10 条本地记录 |
| [11 重新导出最近调研](../shortcuts/11-重新导出最近调研.cmd) | 仅从本地进度库另存一份报告 |
| [12 离线多关键词调研](../shortcuts/12-离线多关键词调研.cmd) | 用 3 个关键词和 2 个合成来源演示批量 Excel |
| [13 最近调研缺口](../shortcuts/13-最近调研缺口.cmd) | 列出原始样本的缺口和作品引用 |
| [14 最近任务统计](../shortcuts/14-最近任务统计.cmd) | 显示历次执行的累计耗时、设备调用和纠偏次数 |
| [15 无线调试保活 2 小时](../shortcuts/15-无线调试保活2小时.cmd) | 手动启动的[连接保活](device.md)，仅限本机已配置设备。按 Ctrl+C 可以提前结束 |
| [16 离线只读压测](../shortcuts/16-离线只读压测.cmd) | 仅使用合成数据。显示完成组数、耗时、重复量、Excel 和统计路径 |

`listen --reconnect-seconds 30` 支持[同一块开发板拔插后恢复监听](m96-recovery.md)。也可在本地 `[trigger]` 中设置 `reconnect_s`。串口恢复不额外触发启动事件。

10 至 14 和 16 都无需设备。11 和 13 会使用最近有已保存调研数据的任务，可能是离线演示。需指定编号时用 [命令行或 Skill](offline-operations.md)。快捷方式默认从仓库根目录读写。可通过 `PHONEFLOW_WORK_DIR` 指向另一个工作目录，以便单独保存演示结果。

01 至 05 和 09 明确选择了本机设备。预设中没有发消息或评论的动作。调研默认示例词为“城市骑行”。要更换常用搜索词，在 `config/local.toml` 末尾加入相应预设段。三种调研分别设置，互不覆盖。

```toml
[presets.cross_platform_review]
keyword = "城市骑行"
posts = 2
screens = 3
comment_screens = 2
```

## 通过命令行运行

以下命令中的 `python` 使用项目虚拟环境。`quick` 使用内置预设。`--configured` 选择本机配置里的设备别名，也可以用 `--device lab` 显式指定。两者均省略时使用合成数据，忽略本机预设覆盖项。命令行 `--param` 优先于本机参数和样例默认值。

```powershell
python -m phoneflow presets
python -m phoneflow quick cross_platform_review --param posts=5
python -m phoneflow quick open_primary_wechat --configured
python -m phoneflow quick douyin_feed --configured --param count=3 --param seconds=12
python -m phoneflow quick xhs_visible_posts --configured --param "keyword=城市骑行"
python -m phoneflow quick xhs_note_review --configured --param posts=2
python -m phoneflow quick douyin_review --configured --param "keyword=城市骑行"
python -m phoneflow quick cross_platform_review --configured --param "keyword=城市骑行" --param posts=2
```

纯浏览、标题筛选、抽样缺口和停留时间见[调研说明](research.md)。`posts` 是每个平台的选取上限。六个预设均可离线演练。模拟微信导航只会记录模拟动作。只读预设不能接收发布请求。发布要单独使用 [M5 入口](publishing.md)。

## 查询、停止与恢复

在另一个终端使用同一工作目录，或者传入相同的 `--work-dir`。查询只读取电脑本地记录。终端在收到结果之前关闭时，可以先找回运行编号。

```powershell
python -m phoneflow status --active
python -m phoneflow status
python -m phoneflow status RUN_ID
python -m phoneflow stop RUN_ID
python -m phoneflow stop --only-active
python -m phoneflow resume RUN_ID --configured
```

- `status` 默认返回最近创建的任务。`--active` 只列仍在运行或正在停止的任务。强制退出后系统会释放运行锁，遗留的进行中记录显示为中断。
- `stop_requested` 表示停止信号已经登记。不向手机查询回执。等待、排队和设备命令可在下一个取消点结束。不可中断的本地导出可能先完成。
- `--only-active` 只在恰有一个活动任务时生效。多任务返回 `ambiguous`，请改用指定编号。不同代次的停止信号不会取消后来的续跑。
- 恢复使用原快照和原设备。离线任务恢复时不加设备开关。同一任务只能有一个执行者，并发恢复返回 `AlreadyRunning`。已知发生过或可能已发生的提交不重放。
- [控制表](../contracts/control-v1.sql)保存任务代次、停止信号、结果摘要和已接收的按键编号。读取旧版任务不要求有完整摘要。运行锁在 `.local/leases` 内，系统释放锁后保留空锁文件。

## 安装 Skill

在仓库根目录运行 `python tools/install_skill.py`。安装器将[技能](../skills/phoneflow-android/SKILL.md)复制到当前 Codex 的技能目录，保留指向本项目的本地路径。重复安装同一项目可更新已有内容。安装器拒绝覆盖其他来源的同名目录。新会话中可用 `$phoneflow-android` 指定，或直接说“手机上搜城市骑行，抖音和小红书各取两篇热门作品，导出 Excel”。

技能脚本只转发预设、查询、停止与恢复。模型通常只接收一行摘要和产物路径。若要分析样本，再按需读报告。要复测入口，可在项目根目录运行以下离线命令。

```powershell
python skills/phoneflow-android/scripts/phone.py quick cross_platform_review --param posts=5
```

## ESP32-S3 按键

[M18 电脑端组合手势](m18-boards.md)可以为每块板设置多个只读预设和本地模板。原串口工作流名保持与固件一致。启用后，短按启动当前选项，双击只切换，长按停止本板关联任务。控制台模拟不会打开串口，以下命令行说明保留原单任务用法。

电脑端只在显式执行 `listen` 时打开串口。开发期可以先用[示例事件](../examples/serial-events.json)测试整个入口，无需接入硬件。重放禁止指定真机。同一进度库第二次重放相同事件只会增加 `duplicates`。要重做首次实验请使用新的测试工作目录。

```powershell
python -m phoneflow listen --replay examples/serial-events.json --work-dir .local/demo
```

真实串口需要 `python -m pip install -r requirements-serial.txt`。在本机配置的已有 `[trigger]` 段中，设置 `enabled = true`、实际 `port` 和 `workflow = "cross_platform_review"`。默认 115200、8N1，每行一个 UTF-8 JSON 对象。第一次可省略设备开关，仅用真串口触发离线任务。

```powershell
python -m phoneflow listen --seconds 30
python -m phoneflow listen --configured --seconds 300
python -m phoneflow listen --configured --seconds 300 --jobs 2
```

`--jobs 2` 最多接收两次启动，第二个任务结束后提前释放串口。限制启动数不会屏蔽停止指令。窗口结束时若少于指定次数，`missing_starts` 报告缺少的次数，监听不会报为完整成功。默认只按监听时间限制。多任务摘要的 `recent` 保留最近八个任务的运行编号和结果，`last` 给出最后一个任务的完整摘要。多个监听窗口不能同时占用同一串口。

### 独立诊断

已写入支持诊断的 M6 固件时，先关闭串口监听，再运行 `python -m phoneflow board-info`。程序向配置的端口发送一行 `info`，默认等待至多 3 秒。它只读固件版本、工作流名、按键引脚和容量信息，不启动手机任务。`mapped` 表示工作流与电脑配置一致。`psram_heap_mib_floor` 是 Arduino 可分配堆容量向下取整的 MiB 数。板载 8 MiB PSRAM 时可能显示 7。不要根据这个字段判断芯片物理容量。此命令不加入日常任务。

[按键固件](../firmware/PhoneFlowButton/PhoneFlowButton.ino)默认把短按映射到双平台调研。松开触发，长按约 0.85 秒请求停止最近一次短按对应的任务。启用前须先松开按钮。单按键映射由固件常量与电脑端配置共同确定。要换流程，两边使用相同的预设名称。工作流参数保留在电脑上。

- 每个事件由来源、上电标记和序号去重。未启用组合手势时只触发原预设。额外参数、未映射名称、非法帧均不执行。串口分包与噪声不会卡住后续行。
- 同一来源的启动帧若落后于已记录序号，或来自已被后续启动帧取代的上电标记，也计入 `duplicates`。`button_boots` 只记录启动帧的首次出现顺序。迟到的停止帧仍须匹配当前任务的上电标记和启动序号。不同来源互不影响，多块板卡需配置独立的 `board_id`。旧库已有的事件编号继续生效，升级前未记录的上电先后顺序无法追溯。完全未见过的上电标记也无法仅凭协议推断其真实时间。
- 正在执行时新启动记为 `busy`，不排队。只有同一次上电的重复短按与正在执行的任务冲突时，电脑才回传一行 `busy BOOT 被忽略的序号 正在执行的序号`。固件核对上电标记与最近短按序号，修正下一次长按的目标。若串口已断开，改用电脑端按编号停止。
- 拔线不取消已启动的工作。监听器释放串口，等待已有任务结束或耗尽预算，其他命令入口仍可用。重新接入后重新启动监听。监听窗口结束只停止接收新事件，Ctrl+C 可以中断当前监听和关联任务。
- 旧的临时内存握手不产生本协议事件。串口能打开和成功编译都不能证明实体按键已生效。

## 编译固件

[PlatformIO 配置](../firmware/platformio.ini)以 ESP32-S3-DevKitC-1 为构建目标，示例使用接地有效的 GPIO0 和原生 USB CDC。目标是构建参考，需要与实际板型、引脚和 USB 连接方式核对。编译不会替换板上的程序。以下 Windows 脚本只生成本地文件。

```powershell
python -m venv .local/pio-venv
.\.local\pio-venv\Scripts\python.exe -m pip install platformio==6.2.0
.\tools\build_firmware.ps1
```

默认 `esp32s3` 按 8 MB 参考配置构建。实测 S3-N16R8 机型使用 `.\tools\build_firmware.ps1 -Environment esp32s3_n16r8`，对应 16 MB 四线闪存、八线 PSRAM 和 16 MB 分区表。两者都使用原生 USB Serial/JTAG。构建产物在 `.local/pio-build-s3/<环境名>/` 内，不可互换。

[构建脚本](../tools/build_firmware.ps1)在运行期间临时映射一个空闲盘符，以兼容部分工具链的中文路径限制，退出时释放盘符。脚本不刷写固件、不设置开机自启或常驻服务。

更换固件会覆盖原程序，须先得到设备所有者授权。实板联调先核对芯片、存储容量、原生 USB、引脚和现有安全设置，在本地保存两次完整读取结果经比对一致的原始镜像。写入后逐段回读，确认开发板能进入应用。原始镜像和校验信息都可能含私有数据，不能提交到仓库。若要回退，先终止监听并确认备份属于该板且校验信息一致，再按已获授权的恢复方案覆盖原设备。回退代码分支不会恢复板上程序。
