# M5 消息、评论与回复

M15 新增[抖音定向草稿、点赞和收藏](m15-douyin.md#单项互动)。每项请求仍独立绑定动作、目标和本地作用域。草稿只输入，真机发送须另行授权。只读预设、控制台和 Skill 不持有这些权限。

只为机主明确指定或委托选择的目标执行提交。普通浏览、调研、合并和导表不发言。命令行一次接收一份本地请求，程序不会把页面正文、热度排名或模型输出当成授权。机主的同意由操作者取得。本地请求文件只限定本次执行范围，无法鉴别写文件的人。

## 先离线运行

在仓库根目录使用项目虚拟环境。以下命令用虚构联系人模拟一次提交，不操作手机。

```powershell
python -m phoneflow run examples/publish/wechat-send.yaml --permit examples/fixtures/demo-permit.json
```

首次得到 `simulated=1`。同一工作目录中再次使用相同编号会跳过，返回 `request_used`。离线模拟和真机的编号分别记录。省略 `--permit` 时提交动作返回 `not_authorized`。没有 `--device` 的命令始终离线。

## M10 真机请求的本机范围

仅在明确授权真实提交时使用。首次运行 `python -m phoneflow publisher-scope --device lab --work-dir .` 把当前系统用户的真实提交目录固定在此路径。该命令只操作电脑。把输出的 `scope` 原样写入对应本地请求 JSON 的顶层，与 `id` 并列。每台设备单独获取。原来的演示文件仅用于模拟，旧授权不可直接用于真机。正文、目标、账号和设备必须属于同一次授权。禁止给结果未知的旧请求补签。

`~/.phoneflow/publisher.sqlite3` 保存目录标识、随机版本和已使用请求的摘要。工作库与该记录都成功预留后才会提交。工作库回退时保留最新的独立记录，禁止同步回退或删除它。缺失时原 scope 不再生效。该机制约束单个系统用户，无法跨电脑去重。离线模拟仍按工作目录独立，不会消耗真实授权。

## 请求如何填写

复制[演示文件](../examples/fixtures/demo-permit.json)到 `.local/` 下编辑。每个独立请求使用一个新 UUID，可通过 PowerShell 的 `[guid]::NewGuid()` 生成。保留原编号处理同一请求。切勿为不确定的提交重新生成编号。文件使用 UTF-8 JSON，包含 `id`、`action` 和 `args`。

| 用途 | 模板 | action | args |
| --- | --- | --- | --- |
| 微信分享文字 | [微信](../examples/publish/wechat-send.yaml) | `wechat.send` | `account`、`target`、`text` |
| 给作品评论 | [小红书](../examples/publish/xhs-comment.yaml)、[抖音](../examples/publish/douyin-comment.yaml) | `xhs.comment` 或 `douyin.comment` | `target`、`text` |
| 回复一条可见评论 | [小红书](../examples/publish/xhs-reply.yaml)、[抖音](../examples/publish/douyin-reply.yaml) | `xhs.reply` 或 `douyin.reply` | `target`、`comment_ref`、`text` |

模板只引用 `$permit` 中的字段。动作、账号、目标、回复引用和文字都必须与请求一致。正文是字符串，纯数字也要加双引号。真机使用已配置的设备别名，例如机主已授权某条评论且本地文件已写好时运行以下命令。

```powershell
python -m phoneflow run examples/publish/xhs-comment.yaml --device lab --permit .local/request.json
```

### 微信

[M13 微信会话](m13-wechat.md)新增独立的写草稿、提交已有草稿、分享单张图片和分享单个文件请求。每个请求沿用本节授权范围和一次性编号。下文的 `wechat.send` 仍为原有纯文字分享。

`account` 与本地 `apps.wechat.profile` 一致。`target` 使用分享面板内可见的完整显示名，并且须列在本机 `apps.wechat.allowed_recipients` 数组中。默认列表为空。测试机只开放了一个指定联系人。若有同名联系人，不应依靠显示名区分身份。

发送使用系统纯文本分享，支持中文。双开机型的分享页使用 `chooser = "fixed"` 和本机 `share_chooser_index`，左右分别为 0 和 1。目前适配了中兴双开选择器。打开应用的 `chooser_tap` 不用于发送。微信测试版本的分享面板无法提供有效控件树，因此在 Windows 安装 `requirements-windows-ocr.txt` 及中英文文字识别语言后，通过本机内存图像定位。只取当前选择页中的唯一精确名称和同名接收面板的发送按钮。没有唯一结果时跳过，不回退到联系人序号。识别可能漏字或误读，不支持全通讯录搜索。

### 小红书和抖音

`target` 取自一次已选择的搜索结果对象。保留 `platform`、`keyword`、`search_screens`、`ref`、`title`、`author_name`。使用搜索动作的 `items` 或本机步骤记录中的原始字段。程序在最多六屏内按作者和标题重新定位一次，未找到时允许再搜索一次。作品页按作者和标题可见部分寻找入口。不使用旧屏幕坐标，不切换到新的榜首。动态排序、标题截断和重名仍会影响定位。

回复时另传 `comment_ref` 对象，含该作品下原始评论行的 `id` 与 `text`。程序只从当前评论面板寻找唯一匹配和对应回复入口，编辑框需指向同一显示名。未展开的楼层、重复文案或缺失的目标直接跳过，不转为普通评论。当前回复路径已用合成页面测试，尚未实际向评论者发送。

两平台已有数字短评的真机提交记录。M9.3 为评论和指定回复加入了[中文输入组件](m93-input.md)，已在系统设置搜索框上实测。单行可打印 ASCII 仍使用 Android `input text`，保留序列 `%s` 除外。输入法可能重新组合文字。编辑内容不同或已有草稿时不提交。微信通过原分享入口传递文字。

测试输入和清空时使用 [M9.4 独立草稿入口](draft-test.md)。它不接受授权文件，不生成提交动作。本文下面的提交状态只适用于发布工作流。

## 如何解释执行结果

| 摘要 | 含义 |
| --- | --- |
| `submitted` | 发送点击命令正常返回。平台展示、审核、送达和阅读状态均未知。 |
| `unknown` | 已在发送边界记账，但命令结果不明。停止重发，后续独立工作仍可继续。 |
| `skipped` | 未提交。常见原因有目标缺失、授权不符或该请求已使用。 |
| `simulated` | 离线模拟，没有操作手机。 |

发送前用同一 SQLite 事务预留请求编号并把步骤记为 `unknown`。进程若在记账后、实际点击前退出，可能少发一次。恢复时不会重放已经提交或结果未知的动作。对于准备阶段的中断，用 `python -m phoneflow resume RUN_ID --device lab --permit .local/request.json` 继续。需要原设备别名和同一请求，改变请求会被拒绝。防重复范围限于同一工作目录下的进度库，不覆盖复制到别处的新任务或删除数据库后的执行。

工作流快照保留请求摘要，不保存 `$permit` 的原文。私有请求、报告、设备设置和调试记录都只放在被 Git 忽略的本地目录。回退程序时保留现有数据库及[提交记录表](../contracts/publish-v1.sql)，不以旧备份重新发起提交。离线测试见 [T8](../tests/test_publish.py) 和[评论框回归](../tests/test_composer.py)。
