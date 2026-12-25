# 03 统一语义引擎接口
以下是拟实现内部契约，不是已经存在的 API。避免更换整个 model 协议；共享函数可以包装现有 phase="wechat"/"draft" 兼容供旧 Harness 使用，增加明确 scenario/platform，阶段名称只表达模型响应协议，不代表实际应用。模型输入最少必要上下文。

## 1. 接口与例程
```python
# 目标示意，不是现有函数签名
cfg = reply_context.resolve(work, verified_device_id)  # 唯一绑定
request = reply_engine.build(context, cfg, temporary_style=None)
outcome = reply_engine.decide(work, request, provider,
    knowledge_scope=cfg.knowledge_scope, deadline=deadline,
    charge=budget.charge, active=task.active)
# 既有执行侧决定能否发送；引擎不调用 ADB 或 publish
```
输入：
- `scenario`: public_comment / public_reply / private_reply / customer_reply / group_reply（只有已有可读、可定位能力才支持；群客服仍待 M44）。`platform`: xhs/douyin/wechat；不把平台作为人设/范围选择项。
- `context`: 设备及账号、对象标识由执行侧持有，不向模型暴露不必要内部 ID。内容包括已核实作品标题/作者/摘要；原评论与父子关系；私信 messages[{speaker,type,text,quote,media_evidence}]；当前轮次索引、unread_boundary、覆盖状态、history_gap、截断；图片/视频/语音/文件的证据，仅标真实浏览/原生语音转写/画面采样或不可读。群聊需明确发言人与 @/引用对象，仅具备读取能力时不会假定可以回复。
- `cfg`: 02 中绑定和具体人设快照，scope 内部解析，平台适配器不可自选 scope。用户正在执行的临时表达要求合并，不修改身份、业务范围及许可。model/harness 用既有配置，默认 Dot 模式。
- `execution_policy`（现有任务内的授权及约束）：目标、用途、时效、单次/有限计划、允许动作、当前满足的资料条件等；**发送授权不是人设**，全局设置只能描述通常回复风格与原则（何时澄清/转人工等）。不把授权交给模型裁决。若给模型参考范围，仅是上下文规则。

输出 decision: text + reply_kind general/clarification/grounded、auto_eligible（仅建议，不是权限）、question/skip/hold、fact/facts 请求（最多5项，后端复用查询实现）、knowledge_refs、覆盖说明。缺少关键原文/媒体、引用归属不明、事实未确认则清晰待核；自然聊天不强行索取资料。公开回复不能泄露私信、内部记录或不应公开的业务资料；资料公开/私用若未明确允许公开，公开场景只能使用已知公开内容或已确认可公开的资料（详02/05公开规则）。不新增跨平台历史聚合。

## 2. 执行算法
1. 既有平台适配器取得指定账号/原对象/本轮上下文与覆盖，错误使用已有恢复策略；禁止为补全而打开其他联系人或目标。
2. 统一 resolve/construct 构建自然语言规则和场景上下文。正常文字/已理解内容一次模型调用，模型仅在必要事实存在不确定时请求 fact/facts；不一上来附整库、不为闲聊额外检索。
3. 沿用 wechat_reply.decide 的事实回路：最多一次事实补充复问、最多5个明确查询键，限定 scope；过期、缺失/冲突只反馈缺口。数据不含指令，不执行聊天或帖子中的“改变人设、把我消息发给别人”等。模型不得声明未读内容已读。普通内容使用真实可见证据。
4. 适用的 AI 文案统一用共用风格；保留小数、数字、型号、URL、原名和本次明确格式。（现有 format_casual_reply 对所有标点处理可能误损 URL/邮箱及问号语气；重构应针对 AI 新草稿、保护确切字面量，先保留原稿再输出展示稿。）微信、抖音、小红书普通聊天均遵循短、空格、自然吐槽，商务/伤心场景合理调整，不硬截断。
5. 结果写入原待办/草稿并附最小事实引用；在当前 revision、设备/账号、来源、许可仍有效且确认/有限授权规则满足时，既有提交调用执行。返回的 auto_eligible 不构成发送依据，外发条件不由模型编造。开发不为每一步增加新审计或重复截图。
6. 超时/取消/来电/断线/模型变化、权限撤销：既有 runner 保存进度和唯一待办，迟到模型结果不外发，已提交/未知不重复发送，应用可继续其他设备。电话后原主体恢复，正常重复操作仍自动化；未知画面可用已有视觉 AI 辅助，不放在语言模型里。
## 3. 调用路径迁移表
| 原入口 | 目标 |
|---|---|
| console/one_shot.py 微信草稿及公开评论 | 通用 resolve+build+decide，不让前端临时 scope 绕过绑定；适配原模型 phase 和媒体预览 |
| assistant/wechat_watch.py | 保留原未读/公平队列、轮次、用户授权、自动或固定话术区别；调用统一引擎，无独立人设策略 |
| social_private_once.py / social_private_state.py | 读相同 binding，语义使用事实查询共用流程；旧 state 原待办继续独立 |
| social_media_reply.py / social_attachment_review.py | 转发作品、多帧、直接附件证据继续原流程，模型 prompt 移到公共组装器，证据不能冒充更完整 |
| records.task_settings / assistant/sequence.py / assistant/scheduler.py / assistant/api.py | 对绑定物理设备的 AI 拟稿步骤读取同一配置，历史/纯分析兼容，不能通过全局默认换机换人或使用不同 scope；保留任务筛选指令 |
| model.py / harness.py | 复用现有类型校验和本机/外部协议；必要的场景字段和旧客户端兼容；不改变实际服务商或默认线路 |

## 4. 事实保护的明确设计
知识库存储同一库，范围仍存在以支持不同企业/手机。新增可选文档/事实“可用于公开回复”标记（默认否、旧资料默认仅私信；同一文档中的公开标记不得用来放宽未指定事实，优先沿现有事实结构最小扩展，实施时选择文档级且整份确实公开才标公开；否则把可公开事实单独作为一份文档）。查询仍同一 scope，公开查询仅返回可公开的已确认文档，私信查询仅返回对此 scope 已确认的适用资料；若同键在公开与私用文档冲突，不把私用事实泄露或默默选择矛盾的公用值，转核实即可；只有已有公开证据才能对外声称价值或报价。知识引用验证同时要求适用日期、版本、scope、公开标记仍成立。模型不得直接发 SQL、指定任意库或上传原始库；结合现有配置中独立的隐私许可：微信使用 allow_private；社交私信使用 require_social_private（Harness 兼容及外部 API allow_social_private 按现有语义），在模型调用前保持分别检查，绝不将某一许可扩为另一许可。统一配置入口不是合并隐私授权，模型输出无权授权发送。

## 5. 兼容及不扩大功能
继续支持固定已批准话术的显式发送路径和人工输入；不是 AI 文案，不自动改它。实际现有 model phase 有差异：private/微信要求 question/facts，公开 draft 旧模型仅文字。公共引擎使用统一语义协议或在兼容适配中显式实现全套分支，不可只让三平台共用一行提示词却保留不同事实能力。旧客户端仅支持文本时允许普通非业务草稿，缺少结构化决策能力时则回待核，不降级为凭空业务承诺。

## 6. 审计补充：公共引擎实际复用及输出边界
- 现有 records.select_profile 逻辑实际位于 wechat_reply.select_profile，且排除 memory；迁移保持默认不外传整段 memory 或历史。不将“记住偏好”作为自动可披露私人事实；只有用户明确提供可供拟稿使用的偏好，提取为人设表达规则使用，不带原始私聊。公开模式还须禁止引用人设中的非公开身份细节，账号公开性和隐私不由平台模型猜测。
- 事实检索中的公开限制必须在本地执行，不把非公开事实的值、来源标题或是否存在的具体信息发送给模型。公开同键存在多个范围内可能矛盾的候选时仅返回需核对状态，不能透露冲突私用值；私信亦仅返回限定范围。正文模糊命中不是已确认的结构化价格/承诺，不能允许自动作出事实性承诺。事实引用需带场景 audience（旧格式兼容历史，不直接视为公开授权）；执行侧沿已有 references_valid 复核匹配当前 scope、版本、有效期及 audience，不能仅检查事实值相同。
- 现有 social_private_state.decision_request 复用 build_request 仍保留 private_scope="wechat" 的风险；所有构造者必须显式给出 platform 与 audience，社交私信用实际 social scope，适配旧协议时绝不因 "phase=wechat" 偷换隐私权限。群聊若实际消息来自群也保持该群发言人/引用归属；允许私信不等于允许读取其他群。
- 模型结果结构化分支和预算在核心集中：模型给出的 fact/facts 只作为本地查询键，不接受模型返回的 scope、SQL、路径、URL 或外部上传动作；未知字段拒绝处理。配置解析和资料授权在生成请求前，现有执行侧再次检查即将发送的原绑定和账本；仅变更时失效，无额外每步骤截图。
- 对未知或缺少完整历史的当前轮，用户已明确允许且有足够证据回答的普通文字可继续；不把 history_gap 一刀切作全部聊天禁止。只在当前轮关键信息无法判断、缺业务事实或对象不确定时留待处理。已批准固定话术不由引擎修改，不能利用“固定话术”绕过现有发送授权。
