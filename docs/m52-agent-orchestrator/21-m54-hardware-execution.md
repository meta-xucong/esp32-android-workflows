# M54 硬件执行层改造规格（设计稿，未实现）

## 1. 决策与现有事实
产品为授权手机操作的 AI Agent，ESP32 是独立物理输入执行层，而非仅启动 PC 脚本。主机做语义规划、观察、调度和核验，硬件提供标准输入；不以规避平台风控、隐匿自动化、绕过权限为目的。现有 M53 完整保留为明确标识的 ADB 兼容模式，不能自动切换到 ADB 写入。M53 的软件目标能力、既有真机证据不能作为新硬件验收凭据。

源码基线 05871144。firmware/platformio.ini 的目标是 esp32-s3-devkitc-1，16MB/N16R8 变体，ARDUINO_USB_MODE=1、ARDUINO_USB_CDC_ON_BOOT=1。实际曾只读握手 M6、16MB、mapped=true、COM4；不能据此断言板上全部连接器接线。PhoneFlowButton.ino/ Button.h 仅实现 info、busy、实体键 start/stop；没有 HID descriptor、BLE 配对或向 Android 发送 HID report 的实现。配置 device.driver=adb 与 trigger.enabled 各自独立，当前没有 HID 适配。ESP32-S3 有 BLE 与独立 USB OTG 控制器，但 OTG 与 Serial/JTAG 默认共用内部 PHY，从 USB 串口可工作不推出 USB HID 已工作；ESP32-C3 原生 USB Serial/JTAG 不是通用 USB OTG，经典 ESP32 不提供该原生 OTG、支持的 BT 模式也不同。不得按其他板型假设此次 S3。

## 2. 结构与硬件选择
首选验证 PC ⇄ 现有 USB 串口 ⇄ ESP32-S3 ⇄ Android 标准 BLE HID（Android 用户正常配对授权）；这样无需抢占现有 USB PHY。BLE HID 键盘/鼠标与绝对触摸屏须分别验证，不能把移动鼠标当像素精确触屏。USB HID 只作为后备物理连接研究：手机必须处于支持 USB Host 的角色并确认供电，PC 传输需要独立物理通路（例如板上已证实的 USB-UART 或其它明确线路）；不可把同一个 USB 设备口既插 PC 又插手机，不能凭板名假设 UART 桥/OTG 同时可用。USB Host 方向不等于 USB Device HID，S3 内 PHY 限制需按官方规格确认。无需为此新造第二套 AI 总控。

`Agent → 既有平台适配器 → DeviceSession（现有租约/授权）→ 统一 InputPort → 已认证硬件或显式 ADB 兼容`
`DeviceSession → ObservationPort（ADB 只读：截图、原生树、活动/键盘/通话/连接与实体人工状态）→ 现有证据/AI`

## 3. 能力矩阵：迁移路径及尚未证明
|能力|现状（源码）|硬件默认候选/边界|
|---|---|---|
|点击、滑动、长按、双击|android.py tap/swipe，原微信双击 wechat_inbox_visual.py 直接 shell input；长按由同点 swipe 实现|标准 HID 直触需手机识别并完成目标验证；鼠标只在实际等价场景使用；旋转/分辨率/映射失效即停。双击保留原窗口时序语义。|
|Home、Back、唤醒、键盘|android.py key/input keyevent，screen.py dismiss-keyguard|用手机支持的标准输入及已明确授权的正常系统解锁路径；不支持的系统键不得伪称可用；PIN只由既有秘密管理本地内存使用、不记日志；不绕过安全锁和限次。|
|中文/英文编辑|prepare_text、write_editor、exercise_draft；ASCII ADB text，Unicode UIAutomator FocusedInput 写编辑器|先验证正常 Android 物理键盘及已选择 IME；拼音候选与实际文字必须可确认，不宣称 HID 键码可直接输入任意 Unicode。若中文无法可靠输入，硬件模式保存草稿/报告缺口，另评估明确许可的正常 Android IME 辅助模式（独立标记非纯 HID），不能后台 ADB 写入；继续保留精确回执和发送许可。 |
|应用/深链接/账号选择|launch/start am，wechat.py share/显式 component，social_identity resolve+start，xhs_live/douyin_live 打开链接|硬件模式未验证前不宣称支持；通过可见 launcher、用户授权可用 UI 完成，账号选择核验保持；系统 intent 和文件导入如作为独立辅助功能必须显式标记、不得偷换硬件控制；现有 ADB 功能仅兼容模式。|
|截图、OCR、树、包/活动、输入法状态|android.py social_layout/layout 等；LayoutSnapshot helper、Windows OCR|保留观察路径；native helper 的读与写能力分隔，硬件模式不可加载编辑器写命令作为观察。仅取授权内容；安全区域黑屏不绕过。|
|人工让权/来电|human_priority.py 物理 getevent 与 focus，call_state.py|必须实测区分真实用户触摸与硬件外设输入（包括 Android 将外接触摸暴露为多个设备），来源不明确暂停。用户持续操作立即让权，孤立误触只按原规则恢复，电话等待。|
|发送/评论/点赞|平台适配器独立许可及一次性提交账本|照旧；硬件下发不等于送达。物理操作证据和业务结果分开；未知提交不得重试或切通道复发。|

底层能力审核还需覆盖 phone.shell / _send / transport.run、runner 直接 CLI、插件/视觉恢复、测试/诊断及 Android helper 命令。输入动作从公共 port 发出；硬件模式只读 ADB 白名单以完整命令语义及明确 helper 类型限制，不能仅匹配字符串关键词，也不能允许任意 shell 脚本、am、wm dismiss-keyguard、input、sendevent、monkey、写 editor；所有入口不得绕过模式。只读 ADB 掉线时没有观察/身份就停止，不继续盲发 HID。运行任务不得换模式；暂停后由用户明确选择，以新租约重读现场，未决发送仍锁定。

## 4. 接口及身份契约（设计）
Host InputPort 提供语义动作与能力枚举，记录 board/device/binding generation、会话、动作号、截止时间、实际传输与结果分类；固件与主机协商版本、支持能力及当前绑定状态，不承载业务文本日志/私人记录；配对、授权与密钥正常系统流程、不能从模型传入。命令护栏包含原租约与当前目标确认；只接受主机已授权单一设备的 bounded action，取消、超时、断连/重启释放输入状态，未知回执不重放；板端明确拒绝不支持动作，主机不得转换成 ADB。回执划分请求已接收、硬件状态/报告已下发、实际 Android 业务结果经观察确认，禁止将前两者冒充第三者。原 M6 启停协议兼容但不能当 HID 证明；旧固件报告不具备执行能力。

设备 ID 仍沿用独立已有 profile；新增硬件绑定记录（板唯一厂商提供身份、受信配对对象、设备/账号、映射、版本及代际），首次与用户核实；COM 号、IP、别名或 Bluetooth 广播名称不是身份。断开、重新绑定或固件变化撤销旧租约和映射。一个板对一个手机优先验收；一芯多机仅支持已验证的逐台切换且同一时刻仅一个实体输入目标，并发须多个独立板或独立链路真机证据。保留每台原 profile 的状态、人设和许可；首台释放全部输入及锁后再启动第二台，明确重新确认目标，不能只用 PC 的 ADB selected serial 当蓝牙手机已切换的证明。没有可靠配对对象身份/物理确认，不允许一芯多机。

## 5. 控制台与迁移
遥控器在“控制哪台手机”同一区显示「硬件控制」「ADB兼容」状态，常用默认是已验证硬件；未配对/不支持/断芯时简短显示「硬件未就绪」，保留读取观察与停止，需用户选择兼容模式方能继续需要输入的操作。详细能力缺口、配对与诊断放高级菜单；原 ADB 用户迁移后明确显示兼容，不强制改变现有配置、不假称硬件模式；旧计划不自动改变执行通道或启动。新安装默认硬件，若未认证不可执行；M53 原数据与草稿不丢、原模型/人设/知识策略不改。开关仍是任务启停而非一堆技术选项。

## 6. 阶段/放行与恢复
A：静态调用图、独立 InputPort，模拟支持/不支持、断开、切模式、白名单，零真实执行；兼容模式全量回归。B：S3 固件独立候选正常配对和 HID 键鼠/直触能力，在本地无关业务的测试界面核验（单设备），需明确授权刷写前备份确认芯片、原版本和回滚。C：在同一实际手机逐项验证点击、滑动、长按、双击、方向/分辨率、Home/Back、中文、自动正常解锁、人工让权和断芯；无法实现的能力明确降级为待验证/不支持而非偷偷调用 ADB。D：三平台原生读取与拟稿任务从真实工作台贯通，不发消息，核对硬件与 Android 两层回执和 ADB 写入次数为零；有具体发送验收授权再核对单一测试对象、防重复，另行验证一板多机。E：独立 Windows/Ubuntu requirements-only、浏览器三轮、固件构建/台架、净化发行和升级回退。真实证据包含版本、目标绑定、能力标志、硬件执行回执与业务观察结果（敏感正文不保存）；合成不能作为真机证明。保持旧 M53 ADB 兼容程序及 M6 固件可恢复；固件备份与恢复须另行批准、核对实际板/分区，回滚后计划维持停止，不恢复旧发送账本覆盖新账本。

## 7. 三轮独立设计审计（已迭代）
正常：PC串口到板、板到手机两段路径分开；现有M6无HID，新增共同port不复制业务逻辑；M53自然目标、三平台与回复状态继续复用。发现最初把 BLE 键鼠当直接触屏与 USB CDC 当 OTG，修正为能力逐项验证和二选路由。
边界：无板、BLE未配对、主机USB变更、断线/取消、输入窗口失焦、未知回执、中文候选、来电/人工、设备旋转和多机同时竞争；增加模式冻结、绑定代际与失效、未知发送不重放、独立观察掉线停车。前端不默认把现有用户转到未验证新模式。
逆向：绕过 InputPort 的现有双击脚本、am/分享、wm、native helper 写入、任意 shell 及外部插件；增设通道分类和完整命令白名单、分离只读/写入，不能以键盘键码/鼠标坐标证明直接触屏或以 COM4 证明绑定正确。单板并发宣传必须两实体证据；若断芯同时 ADB 正常，仍不切到兼容模式。硬件报告不是业务成功。前端正常/边界/逆向均不让状态标签误报硬件已认证。无需额外业务规则或逐步重复截图，仅保留已验证客观边界。

当前仅文档与规则定稿，未刷固件、未改产品代码、未连接/操控手机、未推 GitHub。待开发授权才进入 A。

## 8. 技术依据（官方）
- [Espressif ESP32-S3 USB Device Stack](https://docs.espressif.com/projects/esp-idf/en/v5.1.2/esp32s3/api-reference/peripherals/usb_device.html)
- [Espressif USB 外设概览（芯片差异）](https://docs.espressif.com/projects/esp-iot-solution/en/latest/usb/usb_overview/usb_overview.html)
- [Espressif ESP32-S3 BLE stack](https://docs.espressif.com/projects/esp-idf/en/latest/esp32s3/api-guides/ble/overview.html)
- [Espressif BLE HID 方案](https://docs.espressif.com/projects/esp-techpedia/en/latest/esp-friends/solution-introduction/esp-ble/esp-ble-solution.html)
- [Android 外部指针/触摸输入配置](https://source.android.com/docs/core/interaction/input/input-device-configuration-files)
- [Android 触摸设备分类](https://source.android.com/docs/core/interaction/input/touch-devices)
- [Android 输入法框架](https://developer.android.com/develop/ui/views/touch-and-input/creating-input-method)


完整实施细则见 [M54开发文档总目录](../m54-hardware-execution/README.md)。后续实现按完整细则与验收矩阵，不以本页摘要为单独依据。