# 蓝图能力、可用边界和剩余验收矩阵（M57–M78）

**最新 M78 发布预览：** [总体审计](m78-release-audit.md)。下面保留阶段性证据，旧版本的“当前”是当时状态。最新真实范围与未验收项以本页 M77/M78 段及总体审计为准。

**M58 补充：** 已在 [C2–C6离线收敛](m54-hardware-execution/44-stage-c-offline-completion-gates.md) 独立补齐实际中立原生观察软件、匿名事件及端点证据、网页短点/拖动/失焦观察边界。没有实现新的真实输入发送，也没有把模拟当作C1严格回执通过，硬件后续验收条件不变；本表其它产品证据不变。

目标是可实际使用的遥控器和授权 AI 助手，而非无限扩展规则。不把设备连接等同于交付、不把离线模型或合成样例写成真实测量。正式入口仍为旧 M52-K；M57 为隔离候选，未经机主授权不替换正式版本。M56 [缺口矩阵](m56-remaining-blueprint-matrix.md) 与 M57 [历史续跑审计](m57-history-isolation-audit.md) 说明最新独立软件修复；下表是本轮以产品入口为中心收敛的验收清单。

| 产品能力／用户入口 | 当前代码与验证证据 | 软件状态 | 真实剩余或当前暂缓 |
| --- | --- | --- | --- |
| 抖音、小红书查作品、作者、评论、筛选和导出 | `phoneflow/adapters/{douyin,xhs}_live.py`、`quality.py`、`archive.py`、`excel.py`；M9、M19、M25 原单机真实分项，`test_research.py`、`test_stress.py`；M57 原作品补看根来源和账号隔离 | 两独立入口已落地，保留候选及未获信息标记，不强行给全量结论 | 新机型/UI与真实新增样本覆盖，不重复普通已验项 |
| 明确对象的点赞、评论、回复、分享 | `adapters/{douyin,xhs}_interactions.py`、`publishing.py`、`public_reply.py`、`console/public_interaction.py`；`test_public_interaction.py`、`test_replies.py`、`test_publish.py`；M19/M25既有指定单机实证 | 只对明确目标、明确本次许可执行；不重放未知提交，旧历史可看原内容但无提交特权 | 独立许可下的新版本边界实测；本轮未真实发布、不做批量互动 |
| 文字私信、上下文、统一人设拟稿及授权交流 | `social_private_once.py`、`social_private_state.py`、`social_media_reply.py`、`assistant/reply_context.py`；M39/M40指定测试联系人原真实收发，`test_social_multi_contact.py`、`test_social_runtime_edges.py`、`test_m55_social_revocation.py`、`test_social_scenario_stress.py`（双平台各60轮） | 软件落地，撤权/旧上下文、待办、人工草稿及未知送达闭环；不重复已验基础收发 | 多个实际新来信、不同ROM/账号的专门受控样本；当前不自动外发 |
| 图文／转发帖子／视频理解 | `social_private_native.py`、`social_attachment_review.py`、`video_media_evidence.py`；M39/M40图文及视频视觉实验、`test_social_attachment_review.py`、`test_social_media_reply.py`、`test_social_layout_snapshot.py` | 已实现可见原生内容与有界画面采样，隐匿节点不读取，无法确认则人工待核实 | 新直接图片、引用和多附件真实样本；M77 自有本地 WAV及MP4音轨+3张样本的官方原生理解已通过；平台真实授权音轨接口及完整文件正文仍待合法来源/接口。当前不把截图称作完整音频/全文 |
| 原生通知 → 关联唯一原评论 → 生成建议 | `social_notifications.py`、`social_notification_link.py`、相应通知入口；`test_social_notifications.py`、`test_social_notification_link.py`；M46空态实际记录，M56可见性、同Activity安全退页 | 入口、有限预览、唯一明确原评论及人工核实拟稿已落地。不猜未知布局、不自动拿通知文本作外发目标 | **缺真实非空正向样本**：原生通知直接定位可靠性和自动关联尚未认证；取得受授权样本才能完成实证和必要适配 |
| 自然语言目标与短时计划 | `assistant/goal_plan.py`、`mobile_agent.py`、`orchestrator.py`、`scheduler.py`；M52真实单机轮转，`test_m52_unified_device.py`、`test_m53_goals.py`、历史持久回执 | 限定单机/选择平台、授权会话读取和拟稿，AI根据原生汇总决策工程化落地，失败、停止、预算、未获回执诚实区分；固定动作继续规则快轨 | **新自然语言单机目标真实端到端**仍待验证。任意手机指令或越授权行动不是当前范围 |
| 遥控器首页、多机切换、状态/停止、折叠高级和历史 | `console/src/{App,Home,Phone,Boards,BoardForm,Detail}.jsx`、`recovery.js`、`console/remote_status.py`、`console/service.py`；M56生产32浏览器场景、102 UX、Sites4，精准停止及旧任务卡测试 | 首页简洁，跨设备/平台选机代际和任务状态可信，真实绑定失败仍保留历史导出；旧板卡重新保存、旧历史不伪装可续跑 | 新版正式替换由机主决定，双手机实时任务实况仍需实体验收；非必要监控和CRM不加 |
| 真实设备物理绑定、断线重连、睡眠和人工接管 | `device/android.py`、`screen.py`、`queue.py`、`live.py`、`fleet.py`、`board_routing.py`、M55/M56/M57专项；`test_multi_device_profiles.py`、`test_m55_wake.py`、`test_m56_fleet_scope.py`、`test_m57_history_scope.py`；原M52-K人工让权与无线恢复、vivo非安全锁真机唤醒，双实体曾独立无线在线 | 身份、账号、输入模式冻结及重新取得物理锁再核；历史根链不可洗白；独立任务停止与配置隔离。专用vivo按机主明确要求充电保持唤醒，未将此作为全机默认 | **两实体实际同/异平台并发、断连独立**尚未真实认证，不以模拟代替。安全锁不绕过；需机主正常配置和许可 |
| ESP32原生硬件执行层 | `device/input_port.py`、`device/hardware_binding.py`、`device/hardware_lab.py`、`firmware` 中立试验、`android` 中立观察器、M54 `test_m54_*`；[第43实际证据](m54-hardware-execution/43-pointer-real-receipt-categories.md) | 标准独立硬件契约、受控固定F8真机、BLE实际发现正常配对及认证、固定正向指针移动已证明；严格纯事件回执待最后真正认证，完整还原原M6；生产硬件模式未认证 | C1需原生独立分类样本；C2–6点击/按住/拖动/滚轮、触屏、中文输入法、系统导航须独立正常标准设备实证。不可把鼠标等同触屏。真实一芯多机需硬件独立身份和调度证据；**不是已完成手机业务HID迁移**，不用于平台规避 |
| 商用模型、自主长期运行及微信新增 | `assistant/model.py`、`model`本地授权、调度既有模块；M47/M52已有软件与微信旧单机证据 | 已有有限本地运行和明确模型许可、防超时/越权限；不声称商业API/全天运行已经认证 | **用户明确暂缓微信新增、长期无人值守**；商用独立API需机主合法配置/预算及真实受控验收；不以真实数据消费来假装完成 |

## 从用户角度的结束条件

- 本轮能确定的双平台、遥控器、设备和授权任务软件缺口已有对应修复，不要求机主重复已验普通收发。新动作要能在界面看到状态、停止、失败/未读覆盖，不把无数据误当没有消息。
- 未确认的原生正向通知、原生媒体、真正硬件输入类别和两实体任务并发是集成验收条件，而非凭模拟能兜底宣称完成。保留数据和兼容路线，真实联调按上述新场景逐个受限验证、无需重复旧功能。
- 不因目标是“全部完善”而扩大成非授权平台行为、绕过系统或平台限制，也不从旧报告/模型建议自动创造对外许可。生产实际升级前应按现有 [M52-J发布](m52-agent-orchestrator/16-release-candidate.md) 与 M54发布迁移要求做好用户数据备份，旧历史保持只读/导出，不自动启动实际任务。

## vivo S6 最小真实应用入口兼容验收

机主已授权专用 vivo S6，准确实体 V1962A / Android 10、USB与无线同时关联且无线身份核实。系统包管理确认抖音 `com.ss.android.ugc.aweme` 41.7.0，以及小红书 `com.xingin.xhs` 9.60.1 已安装。各一次标准 Android launcher 启动：抖音返回OK、应用实际前台与进程存在（3377ms），小红书返回OK、应用实际前台与进程存在（3047ms）。原生只读树只按固定通用登录/权限标记过滤，匹配应用节点分别29、105，未找到本轮有限的精确登录或权限标记，故账号登录和授权会话状态仍为**未确认**。仅临时解析应用树作固定标记匹配，不展示、持久保存或导出其它节点正文，不进入会话，不检查信息流内容、不滚动、不点赞、不评论/发送、不替用户确认许可。两应用各自正常返回HOME，最后前台为本机启动器，临时树文件已清除。用户设置的亮屏充电保持唤醒及原10分钟超时不变；中兴未操作。本项是真实入口兼容证据，不能证明实际账号有合法测试样本、私信或媒体工作流已真实跑通。

## 集中验收结果

- 最终产品源码99071e1：Windows requirements-only 1491项（1489通过、2既有环境跳过），Ubuntu从净化commit源码ZIP独立requirements-only 1491项（1488通过、3环境跳过），均零失败。M57 172项专项/旧回归及M55/M56全量证据可复核，双平台各60轮、每平台36联系人与后续来信的离线压力场景均通过。
- 实际生产Vite，前端103 UX及33组真实Chromium合成场景通过，53次纯fixture操作、没有真实手机/API请求；新增旧历史不可续跑但原Excel仍可导出。4 Sites打包测试在相同站点运行器上通过。M57后续仅整理本矩阵、路线和验收文档，无产品代码变化。
- 原正式服务与M6未修改，当前候选不发布不部署。已完成软件独立开发和可复现缺口收敛；其余需实际合规样本、硬件认证或用户明确后置，不以重复回归数量承诺商用完整性。

**M60 实证补充：** 新vivo Android10 Wi-Fi ADB兼容模式的两平台真实公开搜索及准确原结果重访均取得非空数据（各2搜索结果、各1原作品/2公开评论，最终零缺口/重试）。修复小红书头像与作者分离搜索卡、抖音Compose原生评论树，不新增发布能力。最终双系统1516项全量均无失败；详情及剩余实机约束见 [M60真实Wi-Fi只读验收](m54-hardware-execution/48-vivo-adb-public-search-acceptance.md)。C1严格及硬件类别、真实非空私有授权场景、异步双机、微信与长时值守的验收边界不变。

**M61 实证补充：** 抖音当前Compose布局同一原作品的受限只读楼中楼展开已真实通过：一处明确控件展开一次、2条一级与2条同一可见根绑定的嵌套评论。全量语义不会将未验证范围当作采全、不可补范围不自动重跑；新布局未开放回复目标。当前双系统1524项全量均零失败，界面107项/33组生产浏览器/4项Sites通过。详见 [M61公开讨论读取与覆盖](m54-hardware-execution/49-m61-public-discussion-scope.md)。其他未验收或用户暂缓项不变。

**M62 审计补充：** 修复双平台公开评论未知行、重复根评论、复合列表容器导致的错误归属；回复入口完整保留原始post/thread/depth，未验证原位或只读评论仍可查看、拟稿、保存，但不得提交，旧待办在启动前重新解析原始观察。实际vivo小红书同一授权公开作品重新读取1篇/2条唯一一级评论，零缺口/重试；该样本没有楼中楼控件，不宣称小红书楼中楼真机通过。双系统1533项全量、107 UX、4 Sites、34组生产浏览器通过；未外发、不扩大社交授权，已释放vivo供另一任务使用。见 [M62评论归属与地址边界](m54-hardware-execution/50-m62-thread-address-boundary.md)。需实体、用户样本、完整媒体覆盖或用户暂缓项目不变。

**M63 交接补充：** 全局物理租约真实占用不再误报空闲；仅检查同一可信PhoneFlow锁，外部入口/未知显示等待且不可远程停止，未实施the separate project跨程序共享锁接入，也不声称发现所有手机使用。双系统1538项全量、49专项、107 UX、4 Sites、35生产浏览器通过，未操作vivo或芯片。详见 [M63物理租约交接状态](m54-hardware-execution/51-m63-shared-device-handoff-observation.md)。

**M64 AI目标证据补充：** 单平台亦不能把未核实安全退出写成通过，一次HOME后必须确认当前用户默认HOME与主屏实际焦点；保留已读/拟稿结果，拒绝旧/错误窗口、真实编辑器、来电/人工干预。vivo Android10实测虚拟显示null与主显示0并存，独立主屏焦点回读与标准默认HOME精确匹配，0输入；通用焦点保护仅对相同明确主屏证据补兼容。双系统1548全量、109专项全部通过，前端无修改。实际私信目标工作流与实体输入仍分别待验，见 [M64 AI目标停车与主屏证据](m54-hardware-execution/52-m64-goal-parking-primary-display.md)。

**M65中立执行观察补充：** C2/C3新增独立固定短点、点击保持、拖动、双向滚轮的前后原生聚合关联，零旧计数、同一实例、事件代际、有限窗口及类别严格核对。原始Java观察器实际编译并跨语言合成测试，仍不提供真实执行载荷/硬件授权，C1严格证据门未放宽。原一芯多机指先顺序轮转物理控制对象；同一板同时多路独立BLE HID非原方案必需，不成为该目标的额外阻断。现有主机双手机ADB独立任务机制与真正物理旧机释放→新机绑定→反馈逐台轮转分别验收。另修复系统时间倒退导致最新任务/报告错选，保留实际时间及日期筛选。最终1555项双系统全量零失败。参见 [中立手势观察](m54-hardware-execution/53-m65-neutral-gesture-window-correlation.md) 与 [时钟回退](m54-hardware-execution/54-m65-clock-correction-local-order.md)。

### M66: measured timing boundaries for sampled social video

Shared Douyin/XHS passive media reader now brackets native displayed playhead around captures, discards backward-crossing samples, and sends recovered/partial positions to vision as explicit nulls where not verified. V2 invalidates legacy cached media observations for recollection. No complete visual/audio coverage, real transcript, arbitrary seek, new device proof, or new publication entitlement follows. See [M66](m54-hardware-execution/55-m66-social-video-timing-correlation.md).

### M67: current neutral HID subscription gate

Fresh physical observation and execution permits passed but board stage 5 prevented SDK invocation (0 SDK calls, native input count zero); Android was bonded and its input device registered. Candidate now exposes exact standard CCCD callback and SDK readiness and refuses physical prompts until ready. Three firmware builds and offline lifecycle tests, no new real flash or HID output. See [M67](m54-hardware-execution/56-m67-standard-subscription-readiness.md).

### M68: real neutral relative pointer compatibility

Real M67 board standard CCCD readiness, fresh independent physical consents, one SDK accepted relative +X report and native one positive mouse move plus standard hover_enter observed on exact Vivo neutral page. Strict command/native receipt remains unknown/not_verified and production physical certification remains false; separate C2–C6 outputs and multi-device physical ownership are unproven. See [real receipt evidence](m54-hardware-execution/58-m68-native-pointer-receipt.md).

### M70: fixed ASCII fixture (no native adapter or HID output)

Test-only Java fixed ordinary key sequence and Python stable-window correlation now distinguish synthetic exact ASCII key down/up and editor consistency from generic key event counts. JDK compiled bridge 13 scenarios; no runtime observer or device changes. API29 verification gap remains; an API30+ phone may make corresponding evidence possible but is not sufficient by itself. [M70](m54-hardware-execution/60-m70-fixed-ascii-fixture.md).

### M71: genuine non-hardware native input negative

Dedicated Vivo exact installed signed 0.3 observer received one intentionally synthetic Wi-Fi ADB key down/up (2 key, 2 unclassified, 0 mouse) and neutral tap (2 additional touch, 0 mouse). Actual finite gate rejected nonzero baseline and remained blocked; no physical provenance or strict receipt. No board command/new authorization/replay, no app reinstall, original foreground restored. The official updater separately showed Android 10 PD1962_A_7.9.42 latest on this device. [M71](m54-hardware-execution/61-m71-native-adb-negative.md). Remaining actual sample and physical prerequisites unchanged.

### M72: new text after an unresolved media review

Fixed actual batch and per-contact paths that previously left every later unread text frozen in `media_review`. Both platforms now use an exact current authorized conversation and unique append anchor, persist a read marker before red-dot-clearing navigation, and draft new independent text without replacing the prior attachment hold; stale badges/uncertain media/model failures cannot cause accidental publication. The frontend exposes the new draft and still reports the previous media review. Existing single native send ledger is not reused for this double-pending case; automatic new-text dispatch remains separately gated. Real local synthetic calibration source decoding, OCR/visual fixture and evidence interfaces were independently exercised; very-low-confidence local ASR was rejected. [M72](m54-hardware-execution/62-m72-held-media-new-text.md).

### M73: child receipt for independent new text, old attachment remains held

The software candidate now independently supports explicit once or frozen authorized managed reply for new standalone text through existing native selection/identity/composer and one-shot Fence, preserving the original media review. AI semantic independence is explicitly required; ambiguous reference to old unavailable media cannot claim auto eligibility. Separate durable child receipt and draft-only queued later text protect both on interruption, revoke, resume or dirty editor; exact original-source outgoing readback only, no replay. M73 implementation/three-audit evidence and scope limits: [M73](m54-hardware-execution/64-m73-dual-receipt-implementation.md). This is simulated candidate closure; actual authorized new-sample delivery remains untested. Prior M72 archived candidate remains available.

### M75: explicitly authorized local audio file, independent CPU job

Candidate adds bounded local direct voice/video-attachment PCM import with exact held-message occurrence, independent authorization and identity, one cancellable CPU job, no handset lease. Actual private local WAV derived from self-made MP4 traversed the real loopback upload/status route and produced matching Mandarin key facts using verified CPU Whisper; no GPU, no real handset or social content. User can inspect/correct transcript or explicitly request AI draft from stored uncertain machine evidence under existing original-source/private-model checks. No automatic sending or native platform audio acquisition; standalone forwarded video audio remains separate. M73 independent follow-up/child receipts remain unchanged. See [M75](m54-hardware-execution/65-m75-local-audio-review.md).

### M76: mobile public-file acceptance and official audio authority boundary

Android API29 standard user file selector and Playback Capture prerequisites researched from official docs; no verified Douyin/XHS general native audio endpoint or approval. Private roundtrip helper for existing self-owned fixture has three simulated normal/negative checks; later actual explicit Vivo handoff, public self-owned Downloads roundtrip and exact source/device/return hash all matched; temporary file cleaned, no UI or app access. Returned audio decoded byte-identical to previous validated PCM. Actual local M75 HTTP transcriber reached 95s CPU deadline on fully loaded host (97.25s response), sticky timed_out, no result/phone lease/parent change; exact same-file retry regression passed. Prior successful local PCM ASR remains separate evidence, not live platform receipt. See [M76](m54-hardware-execution/66-m76-authorized-mobile-file-boundary.md).

### M77/M78: authorized owned files, native capability selection and release boundary

Official native audio and sampled images were accepted in one actual isolated product HTTP turn for a self-owned 14s MP4 (36.578s). Native capability is explicit, private-file consent and provider identity bound; a submitted/unknown turn never retries or falls back automatically. Existing independent child text receipt stays separate. Local ASR remains an explicitly allowed pre-submit fallback, with no visual claim. Latest M78 rejects unknown protocol item kinds and labels reused existing results. No platform audio acquisition, new social send or hardware certification follows. See [M77](m77-native-multimodal-owned-media.md) and [M78](m78-release-audit.md).
