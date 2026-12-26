# 19 M54-C1 合法中性输入识别及后续逐类认证

## 已验证基线与架构决策

M54-B 的 d536f18 审计确认真实单次 F8 下发和释放、正常 BLE 配对、实体观察与二次授权、隔离回滚，手机事件1/1。不能把这项证据外推为触屏、鼠标、中文或平台自动控制。M6实际板已恢复，生产硬件能力仍未认证。

选择标准 Android 外设能力，不依赖规避平台识别、伪装真人、不改变输入来源或系统权限。
- [AOSP 输入设备配置](https://source.android.com/docs/core/interaction/input/input-device-configuration-files)：相对轴REL_X/Y及鼠标按钮通常识别为鼠标，光标和点击可能模拟部分触屏行为，但需要目标应用接受该来源。
- [AOSP touch devices](https://source.android.com/docs/core/interaction/input/touch-devices)：外接HID触屏、触板及指针由Linux输入能力与Android InputReader分类/配置；触板绝对位置不必然是直触屏。外接数字化器支持、坐标映射和目标显示需在当前OS独立认证，不可推断。
- [Android InputDevice](https://developer.android.com/reference/android/view/InputDevice)、[Android 大屏外设兼容](https://developer.android.com/develop/ui/views/touch-and-input/input-compatibility-on-large-screens)：SOURCE_MOUSE/SOURCE_TOUCHSCREEN是不同输入源，应用可选择不同点击、悬停、拖拽或滚轮行为。
- [USB-IF HID规范及Usage Tables](https://www.usb.org/hid)：采用Generic Desktop Mouse/Pointer及相对X/Y标准usage，描述符只是能力声明，不证明目标Android处理。BLE使用现有标准GATT HID report通路，采用pinned SDK Arduino-ESP32 2.0.17实际公共API。
- [Android KeyCharacterMap](https://developer.android.com/reference/android/view/KeyCharacterMap)、[Android IME框架](https://developer.android.com/develop/ui/views/touch-and-input/creating-input-method)、[InputConnection](https://developer.android.com/reference/android/view/inputmethod/InputConnection)：物理键位到字符依赖布局、修饰键和IME；不是任意Unicode注入。中文拼音及候选提交是IME交互，系统输入法须由机主正常启用。若选择直接文本服务/IME，必须作为明确独立非纯HID通路并用户授权，不混入本阶段。

## C1 软件产物（仅固定小幅指针移动）

- 独立 PlatformIO target esp32s3_pointer_bench_n16r8，BLE名称 PhoneFlow Bench Pointer，协议 firmware profile phoneflow-pointer-bench。M6默认target不包含任何台架。F8原独立profile仍为 phoneflow-hid-bench，已认证的原构建保留。
- Mouse descriptor：报告ID 1，标准相对X/Y，3个按键bit用于常规识别且固定为0。唯一非零报告由固件静态定义为 [0,16,0]，只移动相对X，无滚轮、点击、按键、任意坐标、文本、连发或平台动作。入口和守卫拒绝其他报告。特征值始终保持中性，避免读取时重复取得相对位置；结束仅可尝试零移动报告，不能抵消既有位移或证明手机收帧。主机不接受任意payload；复用原固件实体按键、观察模式无执行、released-state attempt、180s等待/5sarm、prepare/execute、未知不重放。
- 工具必须显式 --profile pointer；fresh info 核对固定profile，keyboard默认不能使用pointer固件，反向同理。观察诊断亦先检查实际firmware身份。新增本地 firmware/bench-pointer-test.html：初始零计数，记录可信 mouse pointermove（按钮必须0）、鼠标按钮异常、触摸/笔与非可信事件分开；正向X仅辅助，不报告实际屏幕像素或HID报告次数。不访问网络、不提交、不存个人资料。页面DOM模拟不是机主实机证据。
- C1通过前禁止添加点击或文字输入；即使C1通过也只能认证对应设备/OS/配对条件下的小幅相对指针。若需证明实际Android SOURCE_MOUSE，用机主正常打开的中立原生观测应用 read-only 读取其窗口中的 MotionEvent.getSource()/toolType/actions，不在网页 pointerType 基础上伪称 Android原生源；应用不获额外敏感权限。

## 逐类认证矩阵（仅用户后续逐项授权的中立页面或本地独立测试应用）

|顺序|能力/路线|固定中性样本、验收|失败与限制|
|---|---|---|---|
|C1|相对鼠标移动（本轮已开发离线）|正常配对，机主保持中立页前台清零，一次固定+16相对X，观察鼠标光标方向及可信mouse移动事件>0、鼠标按钮=0、无触摸/笔/合成事件；一次授权、无重放，零位移清理后无持续移动|不能把像素距离、事件数量、浏览器PointerEvent当标准HID报告数或原生触屏。无事件/触摸类型不符，明确未证。|
|C2|鼠标短点（后续待开发）|C1实机通过后，机主先确认光标在独立无提交测试靶中；单次固定左键按放、靶反馈与鼠标事件源、一次down/up及终态未按|真实鼠标点击，不等价触屏；靶外/焦点失效/释放不确定即停止。|
|C3|鼠标按住/拖动/滚轮（后续各独立profile）|分别测同靶固定一次按放间隔、固定有限拖动中点/终点、固定滚动；只认实际GUI/可见动作及释放，不共用一个结论|鼠标长按不是触屏长按；滚轮不是屏幕手指滑动；拖动可能变成选择而非滑动，应用不支持即记录限制。|
|C4|真实直触屏 vs 触板（路线待实际识别）|若选标准HID Digitizer，先单独验证设备分类与SOURCE_TOUCHSCREEN及TOOL_TYPE_FINGER、显示绑定和分辨率；再在中立靶验证固定点触、稳定长按、单条短滑轨、释放与断连，不进行真实App|需分别支持绝对轴范围、接触状态、显示坐标及旋转。若仅 SOURCE_MOUSE/PAD 或不识别，不认证触屏；绝不通过名称模仿用户内建触屏。|
|C5|物理键盘文字与IME（后续各独立样本）|先验证机主当前普通布局下固定字符到中立编辑框；再验证用户明确选择的中文IME、固定拼音、真实候选与已提交文本，编辑/取消/布局切换分别检验|不能自动改用户IME或读取隐私；拼音候选依赖词库/版本。未证资料留草稿；外部IME/文本服务独立用户许可，不叫“纯HID”。|
|C6|导航/锁屏/复杂应用（后续另立规则）|先各自独立正常系统/中立测试环境验证输入及人工优先，再按明确授权目标验证，不拿C1–5代替业务验收|不得绕过系统安全，未证则保持等待/人工或明确ADB兼容模式，绝不静默切换。|

## 三轮审计和C1真机准入

1. 正常：标准descriptor及固定3字节报告纯C++验证；profile必须显式且与真实固件info匹配；页面可信mouse事件与不同类型清晰区分。生产模式不接入，实际硬件仍M6。
2. 边界：相对位移不能假设固定像素、光标可能在边缘或浏览器外；本轮不做点击，异常按钮、新焦点、连接变化或不确定停止不重放。原M6源码/目标保持，候选flash范围按实际构建新计算且原完整备份先重新验证。任何用户手动操作优先让权。
3. 主动找漏洞：C1没有坐标和任意report入口，所有非中性只有固定无按钮位移；profile错配、伪造来源、合成事件、异常按钮不认作真实指针证据。观察arm禁止输入，动作须新板端attempt + 实体完整按放；不知道是否送达也不能重发。测试样本、身份、日志分开保留私有；正式服务不启用、社交平台不接入。

下一次真机仅在机主另行授权后：确认同板、原M6及整片原摘要，新候选精确恢复范围后正常配对；准备中立页，先完成一次实体观察并自然过期，再新独立 execute attempt 真实ready后用户按放一次，仅固定相对X移动。机主确认实际光标/页面计数；失败或成功后精确还原原APP与实际差异扇区、整片verify、fresh M6。后续 C2/C3/C4/C5逐项设计和验收，本轮不实操。

最终离线证据：Windows requirements-only 全量1334项（1332通过、2既有环境跳过、0失败，181.289s）；M54专项45/45、C++真实Gate/Wire/Button/Attempt/Pointer、UX94/94（含新中性页）、Sites4/4；M6、F8兼容及指针3个ESP32实际构建通过。M6 SHA256 F05A1B639A799E3F60DD6BC937ACC2B1C83D930F1C7192717473831AB3BDE471不变；已认证F8原.bin/ELF私有保存，重编译产物哈希变化不得替代历史实物证据。指针.bin 920608字节，SHA256 DCC478581A8F43975F38AF773202D26A8E1B1D4BD1D54D6455ECE448128E12DB；预计225个扇区，下一次仍须重新核实际范围及原备份。未刷写/未实机操作。
