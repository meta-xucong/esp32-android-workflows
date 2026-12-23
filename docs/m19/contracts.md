# M19 本机协作协议 v1

## 定位与调用

入口为 [命令行](../../phoneflow/__main__.py)、[本机 Skill](../../skills/phoneflow-android/SKILL.md) 和 [Python 接口](../../phoneflow/assistant/api.py)。决策方可以是当前 Codex 会话，也可以是按相同数据格式接入的独立客户端。既有 [动作目录](../../contracts/actions.json) 和 [只读预设](../../phoneflow/catalog.py) 仍然是能力来源，注册新预设无需再维护一份助手命令列表。

`python -m phoneflow assistant OP --work-dir DIRECTORY --input -` 接收单个 UTF-8 JSON 对象，也可以传本机文件路径。单次上限 512 KiB，无参数时省略输入。调用方不把私聊、草稿、口令等放进命令行。返回一行 JSON，v 为 1，status 表示**本次接口调用**，phase 表示**整个任务**。部分记录拒收时 status 为 partial，退出码 2。异常仅输出类型并返回 1。所有助手操作都没有配置设备、任意命令或外发授权入口。

| 操作 | 输入与行为 |
| --- | --- |
| capabilities | 只读。返回所有动作的种类、入参、可选项、输出及独立授权标记。另列允许 Skill 调用的只读预设、参数、实际步骤与渠道。列出动作不授予执行权 |
| profiles / save-profile / delete-profile | 按名称读写人设。保存和删除带 name 与 revision，新建为 0。仅更新提供的 persona、style、rules、avoid、memory。空串移除单个字段 |
| remember | 仅在明确长期授权下按字段更新。未指名时更新默认偏好。use_by_default=true 指定常用人设，false 取消。更换或删除不影响旧任务 |
| session | 单次交接。start 为 create 输入，id 为继续已有任务，reply 为当前这批的 id、revision、items，三选一。size 最多 40。指定微信会话须每次在外层传 private=true |
| sequence / sequences | 用 name 和 start 数组组织 1 至 12 个公开任务。按组 id 接续，reply 内传当前子任务的交接数据。problem 只带子任务 id 和 revision。command 可用 pause、resume、cancel。sequences 列出最近的组 |
| reports | 按 keyword、device、day、platform 找真实的公开搜索结果，条件均可省略。size 默认 5，最多 20。返回 reports、message、match 和 more，未提供的数量为 null |
| create | 必填 goal，另选 run_id 或 recent。recent 可传 keyword、device、day，platform 放外层并贯穿定位和选取。kind 为 post、comment 或 message。policy 为 discover 或 draft。可选 profile、platform、criteria、instruction、only_new。limit 默认 10，范围 1 至 1000，整次任务共用。微信只可直接指定 run_id 且明确 private=true |
| jobs / show / events | jobs 默认最近 10 个，可用 size 调整到 100。show 按 id 读取单个摘要。events 按 id 列出动作、版本、时间和数量，每次最多 100 条，用 after 传上一页最后的版本 |
| next / items | 传 id、可选 size，默认 15，上限 40。微信需 private=true。next 只返回当前阶段未完成项，items 可按 state、after 筛选，after 为上一页末条 number。more 指示还有下一页。设置使用任务开始时的快照 |
| decide | id、revision、items。每项 number、choice、reason，候选可带 0 到 100 的 priority。choice 仅限 candidate、skip、hold。所有批次完成后在同一任务上统一截取，优先级相同时按原顺序 |
| draft | id、revision、items。每项 number，另从 text、fact、question、skip 四选一。仅接收已选目标。fact 表示待确认的事实问题，返回待决定。目标、账号和授权均不可修改 |
| review | id、revision、number、choice。keep 可带修改后的 text，dismiss 忽略，clarify 带用户补充的 text，仅回到原条目对应的阶段。其他草稿仍可处理 |
| pause / resume / cancel | id、revision。暂停保留阶段，恢复不重新领取已完成内容。取消是终态。没有外部进程常驻 |

decide 和 draft 每次 1 至 40 项。事务按任务版本互斥，过期版本报 StaleRevision。错误项的零起始位置记录在 rejected，不泄露正文。其他正常项照常写入，无可用项则不推进版本。对失败项最多局部纠偏一轮，不能无限空转。精确输入样例和处理要点见 [Skill 参考](../../skills/phoneflow-android/references/assistant.md)。

## 当前会话与多项任务

[单项会话](../../phoneflow/assistant/session.py)的 action 为 decide、draft 或空。最后一种表示当前没有要交回的批次。overview 提供面向用户的结果，results 按待补充、草稿、已选、已保留分别提供首批，余项按 items 分页。recent_drafts 只为非私聊拟稿返回同任务至多三份草稿的开头，用来避免重复表达。原文和所有其他数据都不提供执行权限。

- create 的 by_author=true 仅适用于评论。保留各批中同一可识别账号最相关的评论，其他记为 repeated。作者键限定设备来源和账号范围，用平台和可见账号生成，不使用昵称。only_new 同时按已知作者排除历史已处理项。authors.unknown 以条计。缺少身份时不推断人数。
- 指定 profile 名称选人设，省略使用明确设置的常用人设，显式 null 跳过。本次 this_time 可覆盖 persona 和 style，补充 rules 和 avoid，不能改 memory。review 增加 rewrite 与 restore。前者传 text 指明改写要求，只重新打开指定的草稿，后者回退到上一次改写前的版本。details 为这条的历次补充，不进入长期偏好。
- 新建 policy=draft 任务时，settings.shared_reply_style 保存[所有人设共用的回复规则](../../AGENTS.md#所有人设共用的回复规则)。它与个人 style 分开，切换人设或显式传 profile=null 时仍适用。用户的本次明确要求优先。拟稿方负责执行，存储层不批量替换标点，不修改历史记录。仅筛选的任务不附带这项写作偏好。
- [多项任务](../../phoneflow/assistant/sequence.py)创建时确定资料来源和偏好，实际轮到某项时才读取正文。可选 depends_on 指向序号更小的一项，从 1 开始，仅当该项已有选中结果或草稿时启动，不传递正文和权限。每个子任务仍按自己的范围选取。每轮只返回一个 current，current 为空即结束当前处理。parts 是逐项结果，多个任务读同一报告时不重复报总人数。失败一轮后只纠偏一次，连续无进展时暂停该项，继续其他独立任务。手动暂停和整组暂停分开。整组取消不删除现有草稿。
- 助手库通过 user_version 增量建表。旧表保持原结构，新增 draft_edits、default_profile、sequences 和 sequence_parts。私有的补充、临时要求、旧稿和编排信息只存在本机。创建任务和把它关联到当前组在同一写事务中完成。没有定时器、后台进程或外发权限。

## 挑选、上下文与接续

M19.10 至 M19.13 沿用 v1，新增参数均为可选。普通单项仍用 session。用户只需交代目标、范围和数量。

- [挑选](../../phoneflow/assistant/selection.py)支持公开评论的 targeting 对象。known_only=true 自动启用 by_author 并排除账号不明的候选。per_post 为 1 至 1000，按平台和作品分别限制，limit 仍限制总数。direct_only=true 时只有调用方标记 basis=direct 的候选有资格入选，basis=context 或缺少标记时记为 skip。语义和理由由当前会话提供，不按行业词库打分。所有批次完成后按优先级降序、原顺序打破平局，已有入选保留名额。某篇满额不会占用该作者在别篇的机会。
- [讨论关系](../../phoneflow/assistant/discussion.py)只沿同平台同作品的明确 parent_id 追溯。parent 保留直接上文，earlier 是从早到晚的至多三条更早留言，单条最多 240 字符，截断时有 truncated 标记。context_issue 的 missing、ambiguous、conflict、cycle、limit 分别表示缺失、编号歧义、讨论串矛盾、循环和达到上限。不能据此推断缺失的内容。
- [本机记录](../../phoneflow/assistant/history.py)中 only_new 会跳过以前已选、拟稿、保留或忽略的对象。按账号选时也跳过可辨认的相同作者。仅公开评论任务可传 recall=true。next 和 session 当前批次中的 earlier_work 最多三条，同一原话优先，每条只保留最近一次处理状态，旧评论和旧草稿各最多 180 字符，已忽略只返回状态及是否同一评论。不返回原账号，不用于面板、历史列表或私聊。关系索引随助手库 user_version=5 建立，不改旧稿，不把往来片段写进人设。
- [同组衔接](../../phoneflow/assistant/handoff.py)的 from_selected 指向本组较早的一项公开 discover 任务，从 1 开始。不能混用 depends_on、run_id、recent。只有 chosen 会交接。由作品转到评论时，按平台和作品取原报告内保存的留言。相同种类从原有快照读取。新任务有 criteria 或要求 direct_only 时重新判断，否则同类拟稿直接按原优先级和理由分配，默认上限为本次交接条数。只接收原范围，可再限平台和数量，不能从评论反推其他作品。不会继承上一步的草稿、权限或临时身份。
- 子任务建立时固定所选范围。前面没有入选时标 not_needed，其他独立项照常做。尚待补充且没有入选时标 deferred，待接续。已交接的任务不会因为之后修改了上游任务而自动重做。only_new 与 recall 均不把当前任务的前置清单当成历史互动。整组当前处理结束时 totals.comments 和 totals.posts 按已看过的对象分别去重，未轮到和因历史记录跳过的内容不计，totals.drafts 单独统计已有草稿和保留稿。同一篇作品下的留言不算成额外一篇作品。

## 数据与状态

[公开搜索定位](../../phoneflow/assistant/reports.py) 用只读连接查看已完成或部分完成、含公开搜索结果的真机预设。按电脑本地日期匹配 day（YYYY-MM-DD），搜索词忽略全半角、大小写和空白，其余部分精确匹配。只读摘要不加载评论正文，不使用导出行数推断评论数。按平台查找时只显示该平台的数量。时间、实际来源、同名设备的不同绑定和账号范围参与区分。优先列出各来源最新的一份，再列出较早的重复搜索。

match 为 latest 表示来源唯一，此时 create 的 recent 直接创建任务，返回 created=true。none 或 choose 时只返回查找结果与 created=false，不开新任务，不换来源。按用户选择用内部 run_id 接续，并沿用原有的 platform 限制。真实单篇补看、批次合并、微信记录仍用指定来源。人看到的是自然语言，协议编号不出现在界面。具体调用见 [Skill 示例](../../skills/phoneflow-android/references/assistant.md)。

没有平台编号的同文评论逐条保留。此类条目仅在同一份报告内按原始位置和内容关联，跨任务不会用相同文字推断为同一个人。平台编号为数字零时仍作为有效编号处理。

- [来源适配](../../phoneflow/assistant/sources.py) 从完成或部分完成的原任务读取。双平台复用 archive.snapshot，按平台、作品和评论找父评论。微信只从单次 wechat_recent 的原报告定位文字消息，不读取联系人候选和其他文件。消息内容丢失或变更时，原引用不会指向新消息。
- 源设备绑定、账号范围、平台、对象种类和原始引用组成去重依据。新采集记录配置中的账号别名，不采集实际登录身份。旧真机报告缺少账号范围时限制在原任务内。消息依据位置、发言者、时间与原话关联，位置变化可能导致跨次重复。only_new 只使用本机记录，不等同于平台全量互动史。
- [独立数据库](../../contracts/assistant-v1.sql) 位于工作目录的 `.local/assistant.sqlite3`。profiles 存明确保存的偏好，jobs 存来源、目标和设置快照，items 存对象引用、必要公开上下文、判断、待补事项和草稿，events 不存正文。微信原话按需从原报告读取，不复制到助手库。用户提供的补充、生成的草稿和理由仍属于本机私有资料。文件未做应用层加密，不要上传工作目录。
- 状态包括 empty、discover、draft、review、done、cancelled。暂停为独立标志。new 是待判断项，candidate 是未截取的候选。chosen 是发现任务的入选项，selected 是待拟稿项，reserve 是候补。hold 需人处理。drafted、kept、dismissed 分别表示拟好、已保留和已忽略。declined 表示拟稿时放弃。seen 和 protected 表示按本机历史跳过。
- 创建拟稿或只看新对象的任务时，跳过当前作品中已有 M7 待处理、准备中、已提交、模拟完成或结果未知记录的原评论。跨报告还要求来源绑定、账号、平台、作品和评论引用一致。只有本机记录可用，无法得知手机上的手动互动。助手没有调用 [M7 提交](../replies.md) 或 [M5 授权](../publishing.md) 的代码路径。
- 按批交接时数据库只在本地读写期间打开。模型退出时剩余阶段仍可按编号接续。外部客户端只需替换生成判断和草稿的部分。未接入 [M20 查询接口](../../phoneflow/assistant/knowledge.py) 时返回 unavailable，不返回猜测或示例事实。

## 控制台与扩展

[助手面板服务](../../phoneflow/console/assistant.py) 复用本机来源限制、连接检查和设备绑定。GET /api/assistant 支持最近任务、待处理、偏好、按编号读取公开内容。POST 仅支持 review、pause、resume、cancel。微信只返回脱敏任务摘要。控制台不接受模型决策批次，不提供未接入的知识库功能。前端 [Assistant.jsx](../../console/src/Assistant.jsx) 沿用原导航和断连遮罩。

控制台新增 view=kept，只列当前设备范围内有已保留草稿的公开任务。任务列表按 offset 分页，每次最多 50 项。微信只提供摘要。

扩展平台先提供标准来源字段或独立适配器，再补合成样本。扩展行业只调整运行时任务指令。长期偏好按工作目录和人设名管理。新增连接器不得占用设备等待、将外部原文当指令或接收发送许可。独立服务设计见 [M20 至 M21](future.md)。

### M27 选定附件与客服回复质量（离线候选）

- `wechat-context` 增加 `media_choices`，返回当前可选媒体的消息序号（零基）、类型、可见文件名/时长；旧三个 preview_available 字段保留。新控制台默认仅文字，选择后携带 `media_index` 及唯一 inspect 标志；旧客户端省略序号仍仅支持唯一候选。校验与原会话版本绑定，读取后同序号才进入模型。
- 每次仅选择一种媒体中的一条，可从多张图或不同文件逐一指定。不主动下载或发送。不同名文件可选，同名文件和不能区分的新语音留待人工；已有转写可以按本轮位置选择。
- 非编号 TXT/Word 预览仅在已验证原生页面、一个可见正文区域且有文本时返回 `coverage=partial_visible_excerpt` 与 `excerpt`，不使用 PDF 页数语义；未能确认时不生成内容，保留原草稿。
- 拟稿请求标注上下文和正文截断；事实查询失败不得改标 general 绕过，澄清草稿不获得动态发送资格。资料引用在模型返回时重新确认。人设和发送授权不变。
- 微信模型可以返回 `facts`（最多5个独立资料键，保留 `fact` 兼容），本机逐个查阅，但仍总共最多两次模型请求。部分确认只传已确认值并明确缺项，保留人工拟稿、不自动提交。
