# 真机接入与使用

已在一台 Android 15 测试机上跑通过系统导航、双开微信主实例、小红书图文和视频、抖音与 [跨平台调研](research.md)。其他系统版本、应用布局、权限和双开选择器可能不同。命令只在开发者已获授权的设备上执行。

## M10 设备归属

单设备旧配置可继续使用。任务记录本地设备编号与绑定版本。仅临时 IP 和端口的任务无法自动续跑或用来发布，已配对的无线设备应配置确切 `wireless_service`。填入服务名后优先通过对应的完整 TLS 名运行，端口变化不改变归属。原来的无线恢复仅在故障后运行。

同一手机同时有 USB 和无线配置时，两份配置填写相同的 `device_id`、`usb_serial`、`wireless_service` 和 `generation`，仅当前 `serial` 不同。换机要更换编号或递增版本。布局和账号仍在本地配置中。旧任务可以查询和重导。确知来源时可一次性运行 `python -m phoneflow bind-legacy RUN_ID --device lab` 关联旧只读任务，已关联任务不能重绑。该迁移不操作手机。发布请求参见[提交范围](publishing.md)。

## 一次性本机配置

1. 按 [开发环境](development.md) 安装依赖。准备 Android Platform Tools，使用手机已授权的 USB 或无线调试连接。手动设置时可用 `adb devices -l` 找到该机的连接标识。设备断线时见 [排障](operations.md)。
2. 首次把 [配置模板](../config/local.example.toml) 复制为 `config/local.toml`。已有本地配置时保留原文件。将 `device.driver` 改为 `"adb"`，填写 `device.serial`，设备别名 `device.alias` 默认为 `"lab"`。`device.adb_path` 可填写本机可执行文件路径。无线调试端口改变时更新本地映射。
3. 一个配置文件绑定一台设备。多机可在 `.local/` 下各存一份，用 `--config .local/second.toml --device second` 指定。配置、输出和状态库均只保存在本机。别名请用不含设备编号的短名称。
4. 微信单实例保留 `apps.wechat.chooser = "system"`。双开设备可在该节设置 `chooser = "fixed"`、实测的 `chooser_tap = [横坐标, 纵坐标]` 和 `chooser_wait_s`。此模式直接点击配置位置。机型、方向、缩放或选择页发生变化时，需更新本机位置。手机没有选择页时使用 system 模式。

## 多台手机

控制台默认加载 `config/local.toml` 和 `config/local.*.toml`，跳过以 `.example.toml` 结尾的示例。每份配置绑定一台手机，使用不同的 `alias`。可用 `label` 设置控制台显示名称。原有任务继续使用原来的别名和绑定。显式传入 `--config` 时仅加载传入的配置。

各手机独立保存 ADB 地址、账号和界面设置。支持传统 Wi-Fi ADB 的手机可同时填写 `serial`（连接地址）和 `usb_serial`（手机物理序列号）。连接时按物理序列号确认设备，地址被其他手机占用时停止操作。需要跨 USB 和无线共用任务时，两份配置应使用相同的 `device_id`、`usb_serial` 和 `generation`。只填临时地址的配置无法安全续跑。传统 TCP 端口只在可信局域网使用，重启手机后可能需要重新开启。

## 可选的无线端口恢复

从 M9 起，若 `serial` 本身形如 `实例名._adb-tls-connect._tcp`，程序会沿用该实例。若已知已配对手机的无线调试服务实例名，可在本机 `[device]` 中设置 `wireless_service`。填入该设备在 `adb mdns services` 里对应 `_adb-tls-connect._tcp` 的完整实例名，即第一列。多份配置指向同一台设备时保持此项一致。仍要保留原来的 `serial`。

首轮直接使用 `serial`，不额外发现设备。发生 `DeviceOffline` 后，允许纠偏的动作可以在[无线恢复窗口](m96-recovery.md)内等待原手机回来。程序只使用唯一匹配的在线标识。服务发现缓存过期时仍可匹配已连接的完整 TLS 服务名。不会配对、猜测端口或改写配置。时限内未匹配时保留进度。未指定实例且无法从绑定名取得实例时沿用原绑定重连逻辑。提交结果未知时不重发。

M9 已实测独立 ADB 连接断开、重连和原编号续跑，未强制变更系统端口。若手机自动关闭无线调试，程序会保留进度。手机端重新开启无线调试后，可用 `python -m phoneflow resume RUN_ID --configured` 继续，使用原来的工作目录。服务名变化时需先更新本地映射。参见 [本轮记录](m9-device-validation.md)。

## 无线调试会自己关闭时

先区分手机开关已关闭、电脑临时找不到设备和配对授权过期。电脑上 ADB 列表为空并不能证明手机开关已关。Android 15 的[无线调试网络处理逻辑](https://android.googlesource.com/platform/frameworks/base/+/refs/heads/android15-release/services/core/java/com/android/server/adb/AdbDebuggingManager.java#667)会在 Wi-Fi 被关闭、网络断开或接入点标识变化时关闭无线调试。同名 Wi-Fi 在不同接入点之间漫游时也可能发生这种情况。

在本次 Android 15 测试机上，「开发者选项 → 无线调试」没有单独的常开选项。「停用 adb 授权超时功能」处理长期未重连的授权过期。「不锁定屏幕」处理充电期间的屏幕休眠。两项都无需为本工具开启。若固件提供「快捷设置开发者图块 → 无线调试」，可把开关放到下拉面板，方便需要时手动开启。不同系统版本的无线调试行为见 [Android 开发文档](https://developer.android.com/tools/adb?hl=zh-cn)。

### 控制台后台保活

Windows 上双击 [17-电脑控制台.vbs](../shortcuts/17-电脑控制台.vbs)，不显示命令行窗口。打开后找到「无线调试保活」，给对应手机打开开关。首次默认关闭。开启后 Windows 后台每分钟向这台已配对的手机发送一次轻量心跳；关闭网页或退出控制台，不会结束保活。开关保存在本机，电脑重启后打开控制台会恢复上次已开启的保活；不创建开机启动项。

- **后台运行中**：上一轮成功；下面显示最近成功时间。设备忙时让前台任务优先。
- **等待手机重连**：离线时每 15 秒检查原有授权连接。手机恢复后自动继续保活，不会重跑旧任务。仍可从离线提示页关闭。
- **已关闭**：停止保活。下次打开控制台不会自己开启，已在途的一次轻量调用可能先正常结束。
- 不会唤醒或解锁手机、不改手机选项、不重新配对、不换设备。Android 自己关闭无线调试时，仍需在手机上重新打开。需要长期稳定运行时，优先使用已授权的 USB 接入。

### 临时诊断：命令行保活

只在已授权的本机连接上按需试用。手机须先开启无线调试并连到可信网络。双击 [15 无线调试保活 2 小时](../shortcuts/15-无线调试保活2小时.cmd)，或用以下命令指定时长和间隔，单位为秒。

```powershell
.\.venv\Scripts\python.exe -m phoneflow keepalive --configured --seconds 7200 --interval 60
```

- 立即发一次无界面操作的 `adb shell true`，之后每隔约一分钟重复。若 PhoneFlow 的前台任务占用设备，本轮跳过。不会滑屏、唤醒、解锁、截图或修改系统设置。日常任务不会自动启动该工具。
- 只允许同一设备运行一个保活窗口。按 Ctrl+C 可提前停止。到期退出，不注册开机任务，不启动常驻服务。它独立于工作流，`status` 和 `stop` 不管理此窗口。
- 运行结束显示成功次数、因忙跳过次数、纠偏次数和耗时。命令报错后最多再尝试一次，持续失败会退出。检查手机开关和两端网络后再重开窗口。原业务需按原编号恢复，保活工具不会重新提交动作。
- 该工具用于比较闲置期间有无 ADB 通信的表现。有效性取决于掉线原因，无法强制系统常开。如必须长期稳定连接，可以优先使用已授权的 USB 数据线和对应设备配置。

一次 Android 15 实测中，程序运行 7200 秒，114 次保活成功，6 次为前台操作让行，重试 0 次。电脑端 477 次采样均在线，结束时手机仍开启无线调试。测试穿插应用输入与开发板联调，没有全程静置，也没有关闭保活的同期对照。随后人工切换无线调试的测试单独统计。

## 常用命令

下列示例在仓库根目录运行，`python` 指向虚拟环境。保持手机已解锁并允许所选应用使用前台。同一时段避免手动操作屏幕。

```powershell
python -m phoneflow run examples/device.yaml --device lab
python -m phoneflow run examples/wechat.yaml --device lab
python -m phoneflow run examples/xhs-search.yaml --device lab --param keyword=城市骑行
python -m phoneflow run examples/xhs-review.yaml --device lab --param keyword=城市骑行 --param posts=5 --param screens=4 --param comment_screens=2
python -m phoneflow resume RUN_ID --device lab
```

- [系统导航](../examples/device.yaml) 打开设置并返回桌面。[微信](../examples/wechat.yaml) 只调用 `wechat.open`，传入的账号别名须与本地 `profile` 对应。成功指命令正常返回。普通任务不读取前台作为回执。
- [选帖](../examples/xhs-search.yaml) 通过搜索链接传入中文关键词。按屏读取可见的双列卡片，排除识别出的广告和不可排序的条目。按可见点赞数选取至多 `posts` 篇。分页、推荐内容和广告会影响结果，样本不能当作平台总榜。
- [调研](../examples/xhs-review.yaml) 额外对每篇读取至多 `comment_screens` 屏可见评论和公开作者信息。只读屏幕上已经展开的文字，不展开所有回复。浏览动作不会自动提交评论。
- `--param` 覆盖 YAML 中的参数。含空格的参数用双引号包住整个 `"keyword=城市 骑行"`。执行的参数保存到本地快照。恢复时使用同一运行编号、工作目录、模式和设备别名。旧版快照默认为离线，不会切到真机。
- 用 Ctrl+C 中断。默认单次设备调用预算 10 秒，批次预算 180 秒，可在配置的 `execution` 节修改 `call_timeout_s` 和 `run_timeout_s`。调整采集范围时可一并调整批次预算。离线模拟参数 `--fixture` 和 `--faults` 不能与真机模式组合。

## 如何看结果

标准输出只打印一行 JSON。`rows` 为报告条目数，调研时对应选取的笔记数。`comments` 为去重后的文字条数，`gaps` 为存在缺口的笔记数。`path` 指向 `outputs/<run_id>/review.json`，`html` 指向可离线阅读的 `review.html`。中断前尚未到达导出步骤时结果路径可能为空。报告有缺口时仍可正常交付。

| 字段 | 含义 |
| --- | --- |
| `rank`、`screen`、`title`、`likes` | 样本内排名、出现屏次、可见标题和点赞数 |
| `author_name`、`author_ref` | 博主昵称和页面可读取的小红书号。未展示时保留空值 |
| `comments_total`、`comments` | 页面显示的总数和实际采集的文字列表。总数可能包括折叠回复和非文字评论 |
| `gaps` | `author_id_unavailable` 表示未读到公开号，`no_visible_text` 表示未采到可见文字，`not_read` 表示这篇未完成采集 |

页面未提供稳定编号时，作品按作者和标题片段生成本地引用，评论按作品、显示名与正文生成本地引用。重复文案可能合并，改名或改标题的作品可能无法重新定位。这些引用只用于本地分组，不能直接用于发言或定位回复。评论正文仅作为数据，HTML 转义后保存在本机。请勿公开提交报告或原始页面。

## 开发接口与恢复

- [设备命令](../phoneflow/device/commands.py) 通过可替换的传输接口执行一次命令。进程阻塞或停止时回收本次启动的子进程。停止信号还能打断短等待和设备排队。业务层只获得必要输出和错误类别。
- [运行器](../phoneflow/runner.py) 通过 `Action.device` 标记前台动作。连续前台步骤共享占用权，本地导出和退出时自动释放。同一电脑用户使用相同 ADB 标识的进程由 [SQLite 文件锁](../phoneflow/device/queue.py) 串行执行。文件位于用户主目录的 `.phoneflow/locks/`，不记录原始设备地址。没有跨电脑调度和严格的先来先服务保证。
- 读取动作最多纠偏一轮。设备离线时在重试内尝试重连。耗尽预算或仍离线则标记 `interrupted`，尽量导出部分数据。恢复后补齐未完成项并重新生成报告。存在重复风险的手势使用 `retry_safe=False`，结果不明时记入 `unknown`，恢复不重发。
- [小红书适配器](../phoneflow/adapters/xhs_live.py) 在 `xhs.search` 中同时返回按热度排序的 `items` 和按位置安排的 `visits`。对 `visits` 使用 `foreach`，`xhs.review` 在一次访问中收集作者和评论。单独要作者或评论时可以分别使用 `xhs.author` 和 `xhs.comments`。`report.notes` 按 `items` 排名整理已取得的结果并保留缺口。
- 采集使用应用可访问的页面内容。列表位置、控件文本和可读范围变化都可能影响抽样。出现错误时可通过 [操作手册](operations.md) 单独诊断。正常运行不逐步验页，也不保存截图和界面树。
