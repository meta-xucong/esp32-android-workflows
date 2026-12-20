# M7 外部成稿接口

PhoneFlow 负责把本机已经选定的回复目标和外部成稿关联起来。连接器负责传输和生成文字。项目内没有模型、提示词、生成策略、后台轮询或对外监听的网络端口。当前版本已用合成数据和模拟设备测试。真机开关默认关闭。

## 一条命令跑通

在仓库根目录用项目虚拟环境执行。

```powershell
python -m phoneflow reply demo
```

该命令在临时目录运行双平台合成调研，登记[示例请求](../examples/reply-events.json)，连续交回两次同一成稿，最后清理临时目录。预期 `initial=pending`、`result.status=simulated`、`repeat=simulated`、`simulated_dispatches=1`。示例文件第三项演示真机提交事件的字段，离线运行始终使用 `simulated`。演示不读取本机设备配置。

## 自己接一个本地连接器

连接器在本地创建一份 `reply.requested`。先把它和采集任务的运行编号交给本机登记，成功后再将必要的事件字段传给外部服务。生成服务只需返回 `reply.ready`。每个文件使用 UTF-8，内容为单个 JSON 对象。命令行每次输出一行 JSON。连接器应将数据作为文件内容，避免把用户文字拼进命令行。

以下 PowerShell 示例每次创建一个独立的离线工作目录。可以分两次运行，等待期间可以退出进程或执行其他任务。

```powershell
$work = Join-Path ".local" ([guid]::NewGuid().ToString())
$source = python -m phoneflow quick cross_platform_review --param posts=5 --work-dir $work | ConvertFrom-Json
$events = Get-Content -Raw -Encoding UTF8 examples/reply-events.json | ConvertFrom-Json
$request = Join-Path $work "request.json"
$draft = Join-Path $work "draft.json"
$events[0] | ConvertTo-Json -Compress | Set-Content -Encoding UTF8 $request
$events[1] | ConvertTo-Json -Compress | Set-Content -Encoding UTF8 $draft
python -m phoneflow reply request $source.run_id $request --ttl 300 --work-dir $work
```

```powershell
python -m phoneflow reply ready $draft --work-dir $work
python -m phoneflow reply result sample-17 --work-dir $work
```

用 `reply cancel sample-17 --work-dir $work` 撤销单个未提交请求。`python -m phoneflow stop $source.run_id --work-dir $work` 撤销原任务名下所有仍可取消的回复。取消先于交稿时返回 `skipped` 和 `reason=cancelled`。已发出的操作无法撤回。普通调研、ESP32 按键和 Skill 不会自行登记回复。

### 事件字段

| 事件 | 必填字段 | 来源和作用 |
| --- | --- | --- |
| `reply.requested` | `v=1`、`event`、`request_id`、`platform`、`account_ref`、`target_ref`、`context`，抖音和小红书另有 `comment_ref` | 本地发起方提供必要上下文和原始引用。`run_id` 由本地命令另行传入。 |
| `reply.ready` | `v=1`、`event`、`request_id`、`text` | 只接收非空成稿，不接受新目标、动作、设备、账号或命令。文字中的变量名保持原样。 |
| `reply.result` | `v=1`、`event`、`request_id`、`status`，可选 `reason` | 由本地程序返回，不包含联系人的名字、正文、设备地址或手机画面。 |

- 请求编号由本机生成。离线编号最多 64 个字母、数字、下划线或连字符。真机使用小写、带连字符的 UUID。一个工作目录下，M7 编号只对应一个请求，重复登记相同目标不会延长有效期。不要用新编号重试不确定的提交。
- 抖音和小红书使用 `douyin` 或 `xhs`。在已完成或部分完成的调研任务中，按平台、作品 `ref` 和评论 `id` 取得本地 `.review` 步骤保存的原始作品和评论。联合 Excel 的「评论原文」末两列可提供引用。只接受读到的那条评论，不转成作品顶层评论。仅搜索、浏览或缺少目标的任务不能据此回复。
- 微信使用 `wechat` 和本地会话别名，省略 `comment_ref`。原任务用于绑定设备和管理取消。微信目标单独由机主指定，程序不读取聊天记录。`context` 只写生成成稿所需的简短内容。离线示例使用虚构目标。
- `--ttl` 从本地登记开始计时，默认 300 秒，包含等待和排队。已过期的请求在下次查询或交稿时结算，无需后台定时器。成稿到达时只启动一个有限时长的 M5 工作流。原请求和成稿到达之间不持有手机、串口或数据库写锁。

### 回调与恢复

| 状态 | 连接器如何处理 |
| --- | --- |
| `pending` | 已登记，暂未收到可执行的成稿。保留请求编号。 |
| `preparing` | 已有一个进程处理，可能在等待前台或定位目标。重复交稿不会再启动任务。 |
| `submitting` | 已越过最后提交边界，原进程还在执行。此时取消不能撤回。 |
| `simulated` | 模拟完成，没有向平台提交。 |
| `submitted` | 最后的发送命令正常返回，不代表已展示、送达或阅读。 |
| `skipped` | 无提交。取消、迟到时分别带 `cancelled`、`expired`。目标丢失、提交前中断或异常退出也可能跳过。 |
| `unknown` | 最后提交已记账，结果不确定。停止重发。 |

前 3 项是本地状态，后 4 项为结果事件。`reply result` 可按原编号取回结果，不访问手机。`skipped` 和 `unknown` 的进程退出码为 2。文件、编号、配置或授权错误返回 `failed` 和异常类别，退出码为 1。收到错误不要整批重发。

本机以一次事务比较截止时间、取消状态，预留 M5 提交编号并把步骤记为 `unknown`。正常返回后一次事务写入步骤和回复结果。提交前退出的进程会自动释放本地锁，下次访问将本次准备结算为跳过。提交过程中断的记录保持未知。提交前取消保证不执行最后点击，已经打开的输入框可能保留草稿。参考[离线回归](../tests/test_replies.py)。

## 真机接入范围

真机接入沿用 [M5 单次授权](publishing.md)，由本地操作者或已获授权的本地程序准备。外部成稿本身没有发送权限。仅在明确获准后，才在私人配置中启用 `[reply] enabled = true`。保留原运行目录，登记和交稿都显式传入同一 `--device 设备别名` 和配置。交稿时另传 `--permit 本地授权文件`。编号、动作、目标、账号或评论引用和成稿都必须与本机授权一致。普通 M5 命令不能复用已预留的 M7 编号。

- 微信需在 `[reply.wechat_targets]` 中把会话别名映射到 `apps.wechat.allowed_recipients` 中的完整显示名。账号别名须与 `apps.wechat.profile` 一致。M5 动作使用 `wechat.send`。
- 抖音和小红书的账号别名取对应 `apps.*.profile`，默认 `main`。只使用当前登录的实例，不自动切换或鉴别实际账号。动作分别为 `douyin.reply` 和 `xhs.reply`。本地授权的 `target` 保留 `platform`、`ref`、`title`、`author_name`、`keyword` 和 `search_screens`。`comment_ref` 含 `id` 和原评论 `text`。现有 Android 评论输入只支持单行可打印 ASCII，保留序列 `%s` 除外。中文离线演示不代表真机已支持中文评论。

数据库使用原有 `reply_events` 和新增的 [reply_routes](../contracts/replies-v1.sql)。后者只保存执行所需的本地地址、原评论引用与文本、模式、账号别名、动作和截止时间。上下文和成稿不写入这两张表。原始文件、数据库和本机授权仅保留在私有目录，按需清理。回退版本前取消待处理请求，保留整个进度库，避免丢失去重记录。旧版本不识别 M7 的预留编号，切勿将其用于手动补发。
