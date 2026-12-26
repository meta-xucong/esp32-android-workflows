# M58 / M54-C2 C3 原生固定靶诊断观察（仅离线开发）

本轮没有实施按钮/拖动/滚轮HID发送，不连接设备、不刷板、不安装APK、不触业务或社交平台。C1严格同步回执门仍未通过；本诊断不允许提前进入C2/C3真实执行、不改变既有APK哈希pin。沿用[19](19-stage-c1-pointer.md)、[20](20-stage-c-offline-observation.md)、[43](43-pointer-real-receipt-categories.md)的真实证据与限制。

## 独立只读能力

- 原生NeutralActivity下新增固定A/B靶区；只观察这个中性View收到的标准Android事件，不操作系统或应用，不接受外部输入命令。布局变化、失焦或窗口/生命周期中断使进行中的候选失效；没有远程reset、文本、原始事件、截图或网络。
- 原Activity原有/state及/categories计数与C1严格分类保持。新增纯Java NeutralGestures单实例累积诊断：规范touch-stream DOWN/UP（已确认鼠标类source、单指mouse tool、非virtual InputDevice），有效主键状态与同临时源ID，A区域按下释放于A且位移在3%以内：0–500ms为短点候选，500–2000ms为hold候选；A到B的拖动要求至少一个实际MOVE位移证据、同源释放、最大2000ms。坐标仅临时参与本view计算，不披露、上传或持久化。时间只作本地间隔验证，不返回逐事件时间。
- 独立BUTTON_PRESS/RELEASE只作为Android回调计数，绝不与DOWN/UP加成物理动作数；ACTION_SCROLL只记录固定靶内竖直轴正/负次数，不声称实际页面滚动距离或外设报告数。错源、错键、重复/迟到、超长、未释放、位置异常、取消、多点/笔/触摸、历史批量运动均不能成为合格候选。来源ID仅在内存比较，外设provenance仍没有得到证明。
- 独立DUMP+shell UID2000固定只读 /gestures：version/source_kind/nonce/epoch/单调时间，down/up/button_press/button_release/moves/click_candidate/hold_candidate/drag_candidate/scroll_up/scroll_down/invalid/active/exhausted，strict_receipt_eligible=0及execution_authorized=0。无原始坐标、按键码、设备标识、网络和写接口。
- phoneflow/device/bench_native_gestures.py 只是未接执行器的离线有限读收据解析；严格单行/字段/范围，无认证字段为真。要求与原/state同实例同epoch、后续时间不超过2秒、view局部事件计数不超出原Activity聚合、候选不超down/up、拖动不超MOVE。输出恒 strict_receipt_eligible=false、execution_authorized=false、physical_provenance=false。若真实Android映射不能满足这些严格约束，将保留调试失败，不能降级接受。

## 三轮审计

1. 正常：纯Java实跑双回调只增加各自类别且只形成一次click候选，合规短按/hold/drag/两种滚轮方向；Python固定字段同epoch只产有限诊断计数，原C1状态/类别单测继续通过。
2. 边界：候选需正时间、时序单调，保持0.5–2秒，源一致且主键状态符合；跨源、返回A大幅位移、缺MOVE据、无穷/NaN、横向滚轮、重复down、失焦/取消、超时、多路事件不得冒充成功；同nonce/epoch仍须实际新鲜聚合。零个或不完整输入只表示观察状态。
3. 主动找漏洞：单独 BUTTON_PRESS/RELEASE 不作为点击；伪造额外schema字段/真实执行授权/严格验收位、超原始聚合、超计数或坏nonce全部拒绝，active/invalid保留；原/state同样不成为已认证证据。新独立0.3 APK官方SDK35/D8编译、v2/v3单签名者、ZIP与对齐、二进制权限清单、签名DEX篡改单字节拒绝实跑通过（具体artifact SHA/证书仅独立本机验证记录）；不安装，不变正式执行认证pin。

参考：沿用官方 [Android MotionEvent](https://developer.android.com/reference/android/view/MotionEvent)、[InputDevice](https://developer.android.com/reference/android/view/InputDevice)、[View](https://developer.android.com/reference/android/view/View) 的公开事件/局部View API。编译通过不证明OEM行为；尤其 Android实际DOWN与BUTTON_PRESS时序/批量MOVE/scroll正负方向语义需未来中性台架独立样本，与物理授权同步确认，不能根据纯Java样本直接认证。C1严格证据未通过、未发任何新HID动作，因此C2/C3真实验收仍未启动。
