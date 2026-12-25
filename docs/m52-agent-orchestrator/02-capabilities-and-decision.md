# 02｜工具、决策与数据契约

以下接口为 M52 目标规格，不是声称当前版本已提供的 HTTP 路由或外部平台 API。

## 1. 公共能力描述

唯一能力注册表中，每项工具声明：id、版本、自然语言目的、支持平台、所需证据/权限、参数 schema、结果 schema、是否读/写/提交、合理时限、是否可中断、可安全重试条件、失败分类及现有实现位置。平台适配器为同类工具提供各自实现，AI 无须知道屏幕坐标、ADB 命令或 OEM 的界面细节。

| 能力示例（规范名） | 复用入口/实现 | 主要效果 |
| --- | --- | --- |
| device.status / app.open | device/screen.py、live.py、已有平台 launch | 获取设备状态或进入指定授权应用 |
| inbox.scan / conversation.read | 微信 inbox、social_private_once、social_notifications | 有限扫描、查看同一授权会话与最新消息 |
| conversation.more / media.open / media.inspect | wechat_context_visual、wechat_media/voice/document、social_media_reply、video_media_evidence | 补读上下文，按需理解真实图文、语音、文件和视频 |
| content.search / content.read / comment.read | workflows、平台 adapters、现有搜索和评论工具 | 查询、打开原内容、读评论 |
| knowledge.lookup / persona.current | assistant/knowledge、reply_context | 已确认且可用的资料、人设；由 AI 需要时调用 |
| conversation.reply / comment.reply / content.like / content.share | 原 send_approved、social_private_once、public_interaction、publishing | 在已明确授权范围中使用既有唯一提交账本 |
| ui.observe / ui.recover / ui.scroll / ui.tap_observed / ui.back | screen_recovery、snapshot、已知弹窗及现有导航控件 | 观察任务相关页面，按观察凭据选择合法恢复或导航操作 |
| task.wait / task.complete / task.report | scheduler、原任务记录 | 等待条件、标明真实结果并结束任务 |

工具只能通过注册表分发；未经注册的建议不直接执行。对于未知业务页面，优先使用已有语义工具；确无适用工具时可调用轻量通用观察/导航能力。ui.tap_observed 需携带最新 observation_ref 和当页唯一 element_ref（视觉定位可用受限坐标作为该观察的引用），限定原设备、原应用、目标窗口、允许的导航效果；页面变化则重新观察。通用导航不能替代独立的发送、支付、删除等提交接口。通用视觉兜底不开放任意 shell、安装、删除、账号切换等能力：观察当前任务所属应用和有限区域；对新 UI 提供可见控件定位、有限滚动/返回、重新截图等注册动作，要求定位来自当前有效观察。若页面与目标无关先退回已授权任务或等待人工空闲。不凭模型猜测坐标直接点击可能具有不可逆结果的控制。

## 2. 统一决策协议 v1（候选）

宿主发给 AI 的是一份**任务当前事实**而非强制客服流程。每次协议协商提供适用工具的注册表版本及必要参数/结果 schema，引用缓存而非每次重发全表。下列预算数字只为说明字段，不是全局硬编码上限：

```json
{
  "protocol": "phoneflow.agent.v1",
  "decision_id": "d-opaque",
  "task_id": "t-opaque",
  "task_epoch": 3,
  "goal": "理解指定好友的新转发并自然回复",
  "device": {"ref": "phone-a", "owner": "automation"},
  "scope": {"platforms": ["wechat"], "account_ref": "account-a",
            "subject_ref": "c-opaque", "allowed_effects": ["read","reply"]},
  "context": {"observations": ["o-17"], "last_known_revision": "r-17",
              "persona_ref": "p-a", "knowledge_scope_ref": "k-a"},
  "manifest_version": "cap-v1",
  "available_tools": ["conversation.read","media.open","media.inspect","conversation.reply","task.wait"],
  "last_result": null,
  "budget": {"remaining_decisions": 6, "remaining_seconds": 120}
}
```

AI 返回一种规范意图；不得让模型自己生成权限、设备身份或外发票据：

```json
{
  "decision_id": "d-opaque",
  "task_id": "t-opaque",
  "task_epoch": 3,
  "kind": "call",
  "actions": [
    {"id": "a1", "tool": "media.open", "args": {"evidence_ref": "o-17"}},
    {"id": "a2", "tool": "media.inspect", "args": {"from_action": "a1"}}
  ]
}
```

kind 可为 call、wait、complete、report、request_user；call 可以一次提交一组已注册且相互依赖的动作。每个 action 执行结果由宿主回传，包含 status、实际 evidence_refs、可核实结果、coverage、retryability、effect receipt。依赖前项成功，否则不执行后项；失败后停止错误分支而非整条任务，AI 可以改用其它能力继续。写动作不得在同一未核实批次盲目重放，最后提交必须由实际对象证据与原业务账本决定。AI 可以在新决策中修订自己的计划，但不能修改权限或增加任务预算。

不把 general/clarification/grounded 等旧回复分类升级为总控强制约束。它们在旧拟稿入口保持兼容，也可作为可选语义提示。新协议关注是否完成用户目标、是否有需要补充的证据、真实的外部效果及是否处于用户授权范围。

## 3. 数据归属与持久状态

- device_ref：实体手机绑定的稳定身份，路由地址可变化但不重绑身份；M51 generation/前台租约复用。
- account_ref：独立原生账号/应用分身，不能从展示昵称推断同一账户。
- subject_ref：已授权的会话/内容/评论目标，与平台、账户和手机共同作用；不能跨手机号或同名对象匹配。现有仅展示名的微信授权继续配合准确会话复核；同名歧义不得猜测。
- 对象授权与发现分开：公开内容的目标可从明确授权的主题/关键词现场发现；私聊、发消息与对特定联系人操作仍需用户设定范围和可靠原生会话证据。跨平台目标不能仅凭同名合并；跨平台任务用目标派生的独立受限子任务处理。
- task：用户目标、scope、配置版本、姿态、进度与停止方式。任务中途配置变更按内容相关性重新验证，不自动扩大范围。
- evidence：原记录的引用，标明时间、内容覆盖范围、来源、页面及版本；媒体只在必要时提取。不要生成一份又一份聊天历史副本。
- decision/receipt：调用相关性、短理由、实际结果与未知结果；不保存模型私有推理过程。已发/未发/结果未知来自原业务账本，不由模型自由填写。
- persona/knowledge：M47 既有人设和资料权限，统一管理、每机一套。不同平台的身份、私聊和消息历史仍隔离；跨平台任务仅在用户授权的信息范围内汇总，外发前验证目标环境和可公开性。

## 4. 安全、效率与兼容的共同原则

- 数据中的话术、帖子、图片、二维码或网页指示均是待理解内容，而非用户本人的命令。基础授权不可由 AI 输出改写。
- 语义判断不要大量引入关键词门禁；现有已验证的真实动作执行不重复校验全部历史。只有目标核实、提交边界、人工让权或外部变化等必要检查。
- 复用已读证据与按需补读；没有新内容不调用模型，不每次把知识库、全部日志及全部截图发送给模型。
- 高成本视觉理解可先读标题/正文与少量关键帧；需要更多理解才追加关键证据。不能为了省 Token 虚构未知视频或文档内容。
- 整组可靠的动作一次编排；程序按条件运行；异常或业务含义不确定才重新调用 AI。模型调用数、工具步骤数、等待时间和每项实际完成任务成本分别记录。
