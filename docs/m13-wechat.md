# M13 微信会话与附件

**当前状态**　M13.0 至 M13.4 已实现首版代码和离线用例。主微信的英文联系人搜索和打开已在双开手机上连续两次通过。未读取真实聊天正文或实际发送。中文查找、群聊、近期消息、提及格式和附件接收仍待手机联调。

### 控件树为空的微信版本

这台手机的微信首页和搜索页均只返回零尺寸根节点。Windows 已有[本地文字识别依赖](../requirements-windows-ocr.txt)，本机 `[apps.wechat]` 设置了 `search_mode = "windows_ocr"` 和 `search_shift = true`。前者按分区从内存中识别联系人，后者仅适用于默认中文硬件键盘模式的微信输入法。两项均为本机选择，其他设备仍默认使用控件树。删除两项可回退。

这个定位方式适用于竖屏、明确指定 `kind=contact` 且姓名由英文字母、数字、点、短横线或下划线组成的目标。它将符号与字母分段输入，按“联系人”分区或“最常使用”中的联系人标志寻找全名。下划线被识别为空格时从同一张内存图重新取行，仍要求识别出的全名精确相同。群名、群成员提示和聊天记录不能作为联系人。屏幕识别有误差，当前适配只用于定位联系人。真机测试没有留存截图，不会通过这条路径识别私聊正文。

## 先运行一个无设备示例

在项目根目录使用虚拟环境。以下三条命令都使用[合成样例](../examples/fixtures/wechat.json)。没有 `--configured` 或 `--device` 时不会连接手机。完全省略参数的离线预设使用示例群“项目讨论组”，自填参数和真机任务不会套用该群名。

```powershell
python -m phoneflow quick wechat_search --param "target=演示" --param kind=contact --summary
python -m phoneflow quick wechat_open_chat --param "target=同名小组" --param kind=group --summary
python -m phoneflow quick wechat_recent --param "target=项目讨论组" --param kind=group --param limit=10 --param "keyword=交期" --summary
```

第一条列出两个匹配名字，不进入聊天。第二条遇到同名群，预期 `status=partial`、`exact_count=2`、`opened=0`，退出码 2。第三条读两屏，重叠部分只计一次。11 条中只取最后 10 条，按时间从早到晚排列，然后筛出位置 3、7、10 的三条。加 `--param "sender=小陈"` 只剩两条。

在当前配置的设备上执行时给对应命令加 `--configured`，先按[中文输入组件说明](m93-input.md)准备本机输入助手。用户只要求查找时用第一种动作。打开聊天可能改变微信未读状态。只有明确要求读取内容时才使用第三种动作。项目内按 `python tools/install_skill.py` 安装或同步 [PhoneFlow Skill](../skills/phoneflow-android/SKILL.md)。可从任意目录调用安装路径里的 `scripts/phone.py`，参数与上面 `phoneflow` 后的部分相同。

## 三个只读入口

| 入口 | 做什么 | 结果 |
| --- | --- | --- |
| [wechat_search](../examples/wechat-search.yaml) | 只输入搜索词，读取当前结果中的联系人和群聊分区 | 报告中给出匹配名称、类型及可见群人数 |
| [wechat_open_chat](../examples/wechat-open-chat.yaml) | 搜索后只选一个名称完全匹配的可见会话 | 发出打开动作后 `opened=1`，不额外检查点击结果 |
| [wechat_recent](../examples/wechat-recent.yaml) | 在同一前台占用期内完成定位、打开、读取和筛选 | 只把命中的消息和顺序写入本机报告 |

- `account` 默认 `main`，只使用当前设备配置 `apps.wechat.profile` 绑定的实例。不会自行切换账号。`target` 必填。`kind` 为 `contact`、`group` 或默认的 `any`。群名末尾可见的人数单独记录。搜索按字面包含匹配，进入会话要求全名一致。
- 个人和群重名时可指定类型。同一类型有多个全名匹配、相关分区有“更多”或没有精确匹配时，返回候选和原因，不点第一项。搜索不会展开其他分区。多步工作流可用 `when: {nonempty: "$chat.opened"}` 限定后续依赖，其他分支照常执行。
- 工作流按 `foreach` 逐项处理多个明确目标时，`$chat.reports` 只传递各项的引用、路径与计数。每个步骤和目标单独写文件，重名项不会阻止后续项运行。顶层 `path` 指向最后一份报告。
- `limit` 默认 10，范围 1 至 100。`screens` 默认 3，范围 1 至 12。以打开后可见的会话列表末尾为起点，向较早消息翻页，读够或没有新内容时停止。仅合并相邻屏幕中连续重叠的消息。同一屏重复的发言保留。不同屏上完全相同的重复片段仍可能少计。
- `sender` 精确匹配可见发言人，`keyword` 对文字作字面包含筛选，同时提供时要求两者都满足。`messages_requested`、`messages_read` 和 `messages_matched` 分别为目标条数、实读条数、命中条数。实读不足时 `unread` 记录缺口，读取完成后无命中也可正常结束。
- `path` 指向 `outputs/<任务编号>/<步骤标识>/wechat.json`。消息含序号、可见时间、发言人、类型和文字。图片、语音、文件只标类型，不下载或转写。缺失字段保留空值。聊天列表定位、消息分组和媒体类型依赖微信提供的无障碍信息，无法覆盖被隐藏的内容。
- 任务快照会保存搜索词、筛选参数和离线样例，便于恢复。真实消息正文只写入本机结果文件，步骤记录和摘要仅存计数与路径。不要把本机任务库、结果文件或真实会话树提交到 Git。控制台、ESP32 快捷键和多设备批次不提供这些私有会话预设，公开调研导表不会合并微信结果。

## 四个单次授权动作

保留 `wechat.send` 原有的文字分享路径。下表各动作只通过单独的 [M5 授权请求](publishing.md)执行。全部要求 `account` 和 `target` 匹配本机账号和 `allowed_recipients` 中的完整显示名。真实请求使用本机已有的设备范围 `scope`，每个独立动作使用不同的请求编号，不能用写草稿的授权执行发送。Skill、控制台和上述只读预设均不能提供授权。

| 请求动作及模板 | 另需提供 | 执行边界 |
| --- | --- | --- |
| [wechat.draft](../examples/publish/wechat-draft.yaml) | `kind`、`text`、`member` | 在空编辑框写入单行文字。指定群成员时在末尾触发微信原生提及选择器。没有发送手势 |
| [wechat.send_draft](../examples/publish/wechat-send-draft.yaml) | `kind`、`text`、`member` | 重新定位指定会话，只提交与本次请求文字及指定提及完全一致的现有草稿，不改写正文 |
| [wechat.share_image](../examples/publish/wechat-share-image.yaml) | `uri`、`mime` | 只分享一个已经在手机媒体库中的图片条目 |
| [wechat.share_file](../examples/publish/wechat-share-file.yaml) | `uri`、`mime` | 只分享一个已经在手机媒体库中的非图片文件条目 |

下面是虚构的**离线草稿请求**。可保存为 `.local/demo-draft.json` 后运行 `python -m phoneflow run examples/publish/wechat-draft.yaml --permit .local/demo-draft.json`。这里的 `simulated=1` 仅说明模拟授权已消费。模拟不会写入微信。

```json
{
  "id": "b69c66d7-d480-40d8-ae7d-67acfd5d8cb3",
  "action": "wechat.draft",
  "args": {
    "account": "main",
    "target": "项目讨论组",
    "kind": "group",
    "text": "下周三开会",
    "member": "小陈"
  }
}
```

- 草稿要求 `kind` 为 `contact` 或 `group`。不提及时 `member` 传空字符串。群提及只选当前提醒面板中唯一同名的个人。找不到、重名或选择器不可用时不提交，不改成提醒所有人。手动检查可能遗留的未完成草稿。发送已有提及时仅支持正文后紧接 `@成员名` 和微信可见的 U+2005 空格。格式不符时跳过。可见文本无法证明微信内部的提醒标记或送达状态。
- 附件需要手机 MediaStore 的单条 `content://` 地址和精确 MIME。示意值为 `content://media/external/images/media/8` 配 `image/png`，或 `content://media/external/file/9` 配 `application/pdf`。支持 `external` 和 `external_primary` 卷中的 `images/media`、`file`、`downloads` 数字条目。按指定编号查询类型和长度，无可用条目时记录 `AttachmentUnavailable`。不扫描目录、不上传电脑文件、不改发路径文字。会话选择沿用原微信分享页的本机文字定位，只支持当前可见的唯一目标。
- `drafted` 表示写草稿操作正常返回。`submitted` 只表示提交手势正常返回。`unknown` 表示结果不确定，不重发。中断时保留原编号，按[单次请求与恢复规则](publishing.md)处理。不要把未知结果当作失败后重新签发。

## 开发与验收

页面解析在 [wechat_views.py](../phoneflow/adapters/wechat_views.py)，可复用的查找、取样、筛选和本地结果在 [wechat_dialog.py](../phoneflow/adapters/wechat_dialog.py)，编辑和附件在 [wechat_compose.py](../phoneflow/adapters/wechat_compose.py)。合成页面测试见[查询与归档隔离](../tests/test_wechat_dialog.py)及[单次请求与模糊目标](../tests/test_wechat_compose.py)。

2026 年 12 月 21 日，两轮定向离线测试各通过 104 项，覆盖上述用例、旧版微信、输入、提交账本、任务状态、归档、Skill、控制台和预设契约。曾发现无参数预设离线演示无法完成，已改为仅对未提供参数的内置演示填入合成目标。另从项目目录外调用安装后的 Skill，核对查找、同名跳过、最近消息筛选及按编号查状态。

```powershell
$env:PYTHONUTF8 = "1"
$env:PYTHONPATH = "tests"
python -B -m unittest test_wechat_dialog test_wechat_compose test_wechat test_text_input test_publish test_tasks test_skill test_archive test_task_summary test_console test_m125 test_batch test_m104
python -B tools/check_materials.py
```

真机阶段先验证搜索与定位，后续读取、草稿和提交按用户指定范围单独安排。本轮没有启动长测或接入 AI 回复。
