# M58 C4–C6 原生中立观察合同补充

基于 [19](19-stage-c1-pointer.md)、[20](20-stage-c-offline-observation.md)、[43](43-pointer-real-receipt-categories.md)。本文件补充 **合成候选证据的形状与边界**；没有读取实机、访问用户数据、生成HID报告、系统动作、调用生产输入端、更改安全设置或操作社交应用。C1 真实无按钮移动已有观察，严格纯事件回执尚未通过；其门槛完全不变。

## 事实依据及缺口

- [AOSP Touch devices](https://source.android.com/docs/core/interaction/input/touch-devices) 解释直触设备关联显示，而触板可间接指点；绝对轴、旋转、校准和InputReader分类均需独立确认。Android [InputDevice](https://developer.android.com/reference/android/view/InputDevice) 的 `SOURCE_TOUCHSCREEN`、`isExternal()`、`isVirtual()` 是设备/来源信息，非物理身份认证；设备descriptor可对应多个逻辑输入实例，不能凭名称或descriptor推定确切配对实体。[MotionEvent](https://developer.android.com/reference/android/view/MotionEvent) 指出触板可报告鼠标输入源，需按每个指针工具类型分辨，SOURCE值和TOOL_TYPE_FINGER均不足证明外设来源。既有 `hardware_lab` 合成候选仅验证 `source="touchscreen"` + `device_bound=1`，没有这些独立字段，不能解释真实C4样本。
- [InputManager.verifyInputEvent](https://developer.android.com/reference/android/hardware/input/InputManager#verifyInputEvent(android.view.InputEvent))、[VerifiedInputEvent](https://developer.android.com/reference/android/view/VerifiedInputEvent) 自 API30 才有此公共验证接口及事件display ID。返回null不证明非物理输入；可验证字段也不是ESP32确切身份保证。Android10(API29)的vivo不能假称使用该接口，单凭中立Window所在Display ID不足以断定事件关联显示；外接数字化器路线、设备/事件/显示映射仍待独立正常实证，不能靠名字、浏览器PointerEvent、ADB注入或隐藏API代替。
- [KeyEvent](https://developer.android.com/reference/android/view/KeyEvent)、[KeyCharacterMap](https://developer.android.com/reference/android/view/KeyCharacterMap) 指明字符映射依实际输入设备布局，软IME不必产生相应KeyEvent。`matches=1` 可能只是粘贴、系统键盘或合成中的文本，不等于外接C5。IME候选在本机独立中立观察前不自动认定；[官方IME框架](https://developer.android.com/develop/ui/views/touch-and-input/creating-input-method) 与 [InputConnection](https://developer.android.com/reference/android/view/inputmethod/InputConnection) 不构成读取用户私密候选或自动配置IME的许可。不读原字符、候选字符串、键码、剪贴板或用户输入法名称。
- [KeyguardManager](https://developer.android.com/reference/android/app/KeyguardManager) 区分设备安全配置、实际锁定、Keyguard是否显示与SIM等安全挑战。非安全普通锁屏“可显示但deviceLocked=false”不同于需要身份验证的真实锁；已有安全锁配置但当前正常解锁时，可仅观察普通导航。C6只分类中立系统状态，不能据页面改变证明HID因果，也无解锁执行接口。

## 最小候选合同

`bench_native_observation.py` 是纯函数，接收匿名同实例前/后观察形状、正向匿名来源/布局/显示证据标签与严格计数。结果常量 `actual_native_source_available=false`、`certified=false`、`production_ready=false`、`execution_authorized=false`；SIMULATION至多simulation_pass，浏览器必须native_evidence_required，即使ANDROID_NATIVE标签及字段均合也仅candidate_observation/candidate_system_observation。没有实际认证读取源，本轮没有将任何字段接入C1或生产执行。局部随机instance nonce、device/display观察代际与进程内暂存逻辑屏编号display_id只用于本地比较；结果不输出这些值。外设匹配或非虚拟来源标签都只是合成候选形状，不能证明实际证据真实性。

- C4固定中立直触候选：原始source恰好SOURCE_TOUCHSCREEN、tool恰好TOOL_TYPE_FINGER、独立外设nonvirtual匹配、绝对轴、单指down/up恰好各1且同中立靶、事件与窗口display均匹配；仅Window display证据必须报告缺失。不能扩展到坐标控制、按住、滑动或真实应用。
- C5固定ASCII/IME中立编辑候选分别需外设keyboard来源、同布局、同编辑框、文本匹配、无 composing/粘贴/其他输入；IME再需机主已正常选择且未切换IME、独立中立候选已确认。缺少候选观察即不通过，不允许模拟输入、读取文本、任意注入或后台处理。
- C6普通导航与非安全普通锁屏分开，要求真实前后中立系统/靶状态、机主明确观察、无来电、无人工干扰；系统状态归为candidate_system_observation，不归为硬件输入能力。非安全锁样本要求secureDevice=false、secureKeyguard=false、deviceLocked=false均明确，keyguardShowing true→false；有实际身份挑战或未知情形拒绝。
- 同一中立实例、严格递增观察序列/时间、device/display代际及rotation持续一致、零异常/取消/其他来源/干预；不得将单独两个快照当因果证据。切换/歧义则不认样本，所有原生实收仍单独审计。

## 三轮审计（全为离线合成）

1. 正常视角：五类候选，原生标签仍不授权/认证；合成、浏览器和普通系统状态严格分开。新模块没有被生产能力目录/原C1接入。
2. 边界：鼠标、触板、笔、多指、缺up、重复down、仅Window、缺绝对轴、设备/显示/旋转变代、时间倒退、实例切换、来电、熄屏、焦点失效、布局/IME变换、未知独立候选、粘贴或 composing 均不产生合格候选。
3. 主动找漏洞：冒称native、把布尔型混入int、自由文本/字段、伪造枚举字符串、未知secure状态、真实安全/认证挑战字段拒收；普通已解锁但有secure配置的导航不会被误写成解锁能力。公开API29与30的真实能力差别明确保留为现场门槛，未借隐藏接口实现。

专项 `test_m58_native_observation.py` 六项全部通过，`test_m54_hardware_lab.py` 五项相关回归通过；原C1/硬件认证门没有修改。未刷写、未操作真实手机、未启用后台观察或正式服务。
