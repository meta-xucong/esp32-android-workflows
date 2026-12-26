# 29 C1 现场缺口的离线修正：可见性、串口与匿名标准诊断

## 设计目标和已有证据

[28](28-c1-vivo-neutral-acceptance.md)确证原板完整读回/恢复及新鲜安全配对，但没有有效的真实指针接收证据。首轮手机屏幕OFF；另一轮已亮屏但等待第二次独立试验的观察授权超时；旧bond重连显示需第三方APP，忘记准确测试外设后新鲜正常配对可成功。两次现象不能证明鼠标HID不兼容，也不能将失败归因于某个密钥错误、身份地址或OEM实现。原M6和正式控制台继续使用；本轮不连接任何真实手机/板、无ROM和烧录、没有社交平台操作。

## 中立可见性与单会话 host

- [bench_visibility.py](../../phoneflow/device/bench_visibility.py)严格要求独立授权设备标识、固定中性页面URL（只含私网IP、端口、/pointer）、实际新鲜页面实例nonce、严格Awake/display ON、非安全且解除锁屏、准确前台、页面可见、五个严格整数0；每个状态必须真实来自可信读取来源。时间、序列和连续性均验证，任何缺证/过期/错页/其它应用/点击/触摸/人工接管/离线/连续性中断/epoch变化永久废止此次授权。两张孤立截图或用户说「已打开」不足以建立连续性。
- [bench_visibility_source.py](../../phoneflow/device/bench_visibility_source.py)独立解析严格的Android原生power、keyguard和foreground字段，拒绝缺失、重复、矛盾或伪造；独立解析中性页PF-LAB固定ASCII标记，要求当前实际页面标记唯一，及独立真实device/page绑定与本地可信连续epoch。默认模拟；Native模式额外要求可验证的已授权可信读取回执。模拟reader不具备实机执行资格。
- [网页](../../firmware/bench-pointer-test.html)由本地Web Crypto每次加载生成32位小写非零随机nonce（不从config或URL伪造），呈现PAGE visibility/focus、五个计数和本地单调变更epoch；焦点丢失/恢复、页面隐藏/可见、任何pointer事件、清零均改变本实例epoch。无随机源时标记unavailable。网页不读取私密数据、不请求网络、不存储任何观察数据。页面epoch只证明这张页面自己观测到的事件，不等于真实Android系统连续状态；两者缺一均不允许执行。
- [bench_probe.py](../../tools/bench_probe.py)新增离线run_neutral_session：在同一个明确已打开的串口exchange内，第一次fresh观察BEGIN和实体按放、确认观察授权自然5秒期满、第二个独立BEGIN且新鲜released状态、独立实体按放、新session和attempt；串口读查询前后及每个真实ready、PREPARE、EXECUTE之前均需guard严格True。序号倒退、身份/配对变更、同旧session、看门狗或物理超时即停；只允许只读诊断轮询，不重试BEGIN/prepare/execute。观察授权绝不转为执行。host的5秒arm和600ms准备窗口不因读取或guard耗时扩展；未知执行结果绝不重放。实际可信Android/page连续读取来源尚未接通，旧pointer无guard执行CLI明确在导入串口前拒绝；既有keyboard历史B手动入口与pointer只读inspect、observe、diagnose保留。纯模拟编排与fixture通过不代表真实执行已经可用。

## BLE / HID 匿名诊断、标准兼容而非放松配对

[BenchBleDiag.h](../../firmware/PhoneFlowButton/BenchBleDiag.h)、现有固件回调及 [bench_ble_diag.py](../../phoneflow/device/bench_ble_diag.py) 增加严格关联的v2 ble和v2 hid只读诊断，来自同board/boot/generation；每份帧长度严格512以内、无额外字段，不是command receipt。CLI diagnose-ble、diagnose-hid先核对实际fresh profile identity才显示。固件内部用于现有安全比较的peer地址不会导出，诊断通道只含既有需本机保护的board/boot关联标识与匿名计数，不新增peer地址、密钥、PIN、键码、坐标、任意报告或其他内容。计数饱和而不回绕。ASCII语法只增加两类带nonce读查询，不能据此授权。

- BLE：物理窗口次数、connect/reject及原因、请求加密/SDK返回结果、认证事件/成功/失败/SDK fail_reason&auth_mode、认证分类（stack failure/peer mismatch/link invalid/mode rejected/verified）、断连及原SDK数值reason、拒绝的安全请求/PIN提示计数；仅数值分类，不对未知OEM提示武断翻译。
- HID：最后一次非中性固定报告阶段（未调用、characteristic缺失、固定报告不符、策略拒绝、连接不存在、CCCD未启通知、GATT interface未捕获、SDK接受/拒绝），累计action/neutral、SDK调用/接受、接口与notify状态、SDK返回码。neutral释放不会覆盖最后一次非中性阶段。SDK接受仅意味着本地发送API接受，**绝非实际手机InputDevice或页面送达**，没有delivered字段，不能替代页面/指针与原生来源证据。
- 不改变SC_BOND、IO_CAP_NONE、16B密钥、正常系统配对、已认证单连接、物理配对窗、不自动广告/重放和授权、固定C1报告。新回调记录匿名字段，不把诊断作为认证输入；对于IO_CAP_NONE本不应出现的PIN/key确认回调额外锁死当前连接，不会将SDK接口要求的数值返回当成可用授权。芯片端和手机端仍需要各自真实身份绑定。

根因路径：实际AOSP的HID Host是系统profile，不保证厂商定制设置的通用提示精确解释。Android10 [BluetoothHidHost](https://android.googlesource.com/platform/frameworks/base/+/refs/heads/android10-gsi/core/java/android/bluetooth/BluetoothHidHost.java) 源码描述已配对设备的系统连接接口，但属于隐藏API，因此不调用隐藏binder、不强开系统profile、不建议安装未知第三方软件。Espressif [GAP API](https://docs.espressif.com/projects/esp-idf/en/v4.4.5/esp32/api-reference/bluetooth/esp_gap_ble.html)定义认证完成与安全事件；本机Arduino 2.0.17的BLEDevice.cpp确实只在ESP_GAP_BLE_AUTH_CMPL_EVT转调onAuthenticationComplete，SDK头文件明确fail_reason仅失败时有效、auth_mode为认证方式。已实现诊断只在SDK success=false时保留错误码、成功时记录模式；既有逻辑仍需成功、同peer、有效连接且SC_BOND位。下一轮先在中性设备标准配对及明确重连窗口前后比较这些匿名计数；若无connect说明手机没有到达GATT，若有connect但无认证回执则继续诊断安全事件，若stack失败或peer/mode拒绝则查对应标准约束。重新发现/重连只有已独立核实的同一终端及该物理窗口，正常OS连接、安全回执成立才能询问后续物理动作；不通过就明确失败，必要时只能由用户同意忘记准确测试外设重新标准配对。不能在缺真实事件前放宽SC_BOND或伪造配对/设备类型。

## ROM与真实验收边界

实际最终指针诊断固件922624字节、226扇区（SHA256 E2E55FEE3BE9B24AAB988C0F78A774346E4A7409B3FDEC2773A16CB2868E5936），历史原指针镜像不再是新候选。原完整16MiB每块≤225扇区，原始以及新候选独立范围需按当前镜像实际对齐大小确定；工具保留225并支持显式226审批范围（225+1两次摘要，原片完整19块后独立范围两次）。其它尺寸拒绝；下一轮必须核对新候选hash和确切恢复区，不允许沿用旧范围。当前没有刷写，已恢复的真实M6不变。

三轮审计：正常路径同一串口的两次实体动作独立完成，浏览器可见的nonce/epoch/计数与固件匿名诊断各自职责明确；边界路径任何锁定/熄屏/身份、页面实例、协议帧、时间、连续观测、旧授权和错误SDK状态失效均禁止执行；逆向漏洞验证拒绝合成来源、错误profile、诊断充当命令、额外私密字段、双实例、重复授权、发出结果未知、非预期范围。只读诊断不可证明真实鼠标事件，更不可概括其它输入或平台能力。

额外的隔离[Android原生观察器原型](../../android/bench-neutral/README.md)可用已缓存SDK35/JDK17/R8离线编译Java并生成DEX，有仅shell UID+DUMP只读Provider、纯原生页面、无网络/输入/跨应用权限、非零页面nonce、原生本地事件与focus/lifecycle/power变化epoch。它始终明确continuity_verified=0，使用独立PF-NATIVE实例和native_lab_prototype证据类型，不伪装既有PF-LAB/HTTP来源，不接当前执行接口。未打包签名APK（当前环境缺aapt2/apksigner），未安装手机，未实证OEM回调覆盖和真实来源。原型未来需专门目标类型、设备身份和可信回执协议并审计、正式APK签名后才能验证。

真实下一步：先在原M6正常运行时独立完成可信中立观察器的实体证据（准确身份、持续亮屏前台、原生/页面epoch变化真实记录）。尚未接入可信观察器之前不开放C1执行。之后经用户单独授权才按新确切候选范围、完整原恢复与无写预检进入中立测试；先只做匿名配对事件及正常重连接验证，再使用同串口的新观察/新执行两次实体按键，且只发送一次固定无按钮相对移动。手机状态改变或接收无证均结束并恢复原M6。

## 本轮最终验证

Windows requirements-only全量1395项、1393通过、2既有环境跳过、0失败（359.567s）；此运行覆盖新增host/可见性/单会话/诊断的全部逻辑。末尾补入固件异常PIN提示锁死及一项静态用例，最终M54专项107/107通过，最终三个ESP32-S3固件目标全部编译通过；原M6 build SHA256 F05A1B639A799E3F60DD6BC937ACC2B1C83D930F1C7192717473831AB3BDE471与基线一致。C++ host边界回归通过；前端UX101/101（新增4项页面nonce/可见性/epoch测试），未修改正式前端代码，复用此前生产浏览器验收。独立Android原型Java/SDK35、纯Java epoch和权限静态回归、D8 DEX 14400B均通过，未包装或安装APK。真实连续性/指针送达、vivo旧bond重连原因仍未实证，不能从模拟或匿名SDK回执声称通过。
