# 01 现状调用链与逐文件迁移
基线源码核查：firmware/platformio.ini 目标 esp32-s3-devkitc-1 和 n16r8；PhoneFlowButton.ino/ Button.h 仅 info、busy、start/stop，不含 HID。此前 COM4 的 M6/16MB/mapped=true 只证明板连接，不证明输入。正式 profile driver=adb，独立 trigger.enabled=true。所有常规输入并非经过硬件。
|现文件/组|现职责与特殊绕口|迁移或明确保持|
|---|---|---|
|phoneflow/device/android.py|Android.shell/_send、launch/start am、tap/swipe/key/text、write_editor/exercise_draft、social_layout/focus、transport.run|分为明确定义只读观察与 InputPort；禁止平台直接以通用 shell 实现硬件模式写入。|
|device/commands.py|Control timeout/cancel、子进程和 transport|传到统一执行上下文，观察与输入分别计数；内部原始 transport 仅由相应实现持有。|
|device/screen.py|wm dismiss-keyguard、系统 PIN shell 输入及 enter、状态检查|状态保留；唤醒/系统正常解锁必须走已认证的输入能力，原凭据安全和失败限次不变。|
|device/text_input.py、android/input/{FocusedInput,DraftProbe,LayoutSnapshot}.java|ASCII input text、Unicode helper 写/测试草稿、只读快照|将写/读分开；硬件模式只调用经过审计的纯读快照实现，不运行携带写逻辑的通用 helper；任意 Unicode 能力先证实。|
|device/human_priority.py、call_state.py、device/queue.py、ownership.py|实体触摸观察、前台/来电、跨进程物理租约|保持，扩展硬件绑定与独立板资源租约；不以自动输入误判人工，不忽略无法区分来源。|
|adapters/wechat_inbox_visual.py|直接双 input tap 的 shell 脚本|迁移到语义双击，不允许硬件模式绕过。|
|adapters/wechat.py、wechat_compose.py、wechat_ocr.py|启动、双开选择、ACTION_SEND 分享、@/文字输入、content query|导航和编辑进入 InputPort；仅已认证的独立观察查询保留。文件分享等系统辅助显式分类，不能隐蔽写入。|
|adapters/wechat_inbox/context_visual/dialog/views/message_meta、wechat_* 媒体助手|未读、历史、媒体打开、OCR与视觉恢复|保留页面判定/查看与证据；开关页面、手势归端口，旧相片和不完整对话不阻塞新独立消息。|
|adapters/douyin_live.py、xhs_live.py、social_identity.py|am start/深链接/显式组件；resolve-activity|resolve 只读；硬件导航必须走可见 UI 或标记不支持。其余 douyin_*、xhs_*、social_private_*、composer、forward、public_reply：共享输入契约。|
|assistant/screen_recovery.py、repair.py、runner.py、live.py、runtime.py、entry.py|未知页恢复、创建 Android/调度、CLI/技能|只能持有已授权会话/端口，不接受模型原始 shell/任意坐标。|
|assistant/scheduler.py、goal_plan.py、mobile_agent.py、orchestrator.py、agent_cycle.py|M53 目标、模型、能力选择、回执|保持原计划/账本；注入实际端口能力，拒绝前置/部分完成明确。|
|console/{service,access,device_unlock,session_unlock,plans,mobile_service,one_shot,wechat_service,social_private}.py|入口、配置、PIN 和允许发送|统一模式、设备绑定、权限。不提供另一条直接 ADB 写入口。|
|fleet.py、fleet_store.py、board_profiles.py、board_routing.py、board_status.py、buttons.py、resident_keepalive.py、keepalive.py|设备/板资源与状态/按键触发|一个绑定契约，旧物理按键功能独立；保活不可改变硬件模式或主动替代控制。|
|draft_test.py、input_test.py、share_probe.py、social_private_probe.py、stress.py、__main__.py|诊断、测试、CLI|诊断读与输入分开；真实写诊断必须用户明确选择兼容/硬件、授权测试环境。生产入口不可伪装夹具执行。|
实施 A 建立静态调用清单，检查 shell、_send、transport.run、subprocess、launch/start、Java instrumentation 与 CLI；搜索仅是发现手段，逐个检查语义和构建调用测试，新增未分类入口构建失败。模式必须在最底层分发处约束，不依赖 UI 隐藏。新增接口用 [03](03-host-port.md)，逐平台验证用 [06](06-business.md)。