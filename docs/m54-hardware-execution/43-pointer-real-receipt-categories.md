# M54-C1 单次真实硬件正向移动、严格回执缺口及诊断补充

## 已验收实证
- 同boot已标准配对，持久宿主新独立观察/执行，实际8次完整按放（含此前配对/测试），最后单次执行时序：info读取281/0/297ms、prepare前观测297ms、prepare ACK16ms、arm剩余3109ms、最后原生观测296ms，实际prepare至执行312ms。严格600ms窗口/100ms余量未放宽。仅一次EXECUTE提交，实时transport结果unknown，native_receipt=not_verified。随后串口收到迟到动作回执（不重放、不用它代替认证）。
- 独立事后读回：同boot板 HID actions=1、neutrals=1、sdk_calls=1、sdk_accepted=1、stage=7、sdk_result=0、interface_known=true、notify_enabled=true；仍paired、真实auth_ok=1、无其它连接。vivo同实例原生观察器仍前台亮屏，mouse_moves=1、positive_x=1、mouse_buttons=0、touch_pen=0、unclassified=1、epoch 6→8。证明实际硬件进行了一个正向指针移动而无按钮；同步严格纯事件证据仍未通过，不将事后证据改写成实时verified，不声称未知事件来源已明。
- 精确取消vivo测试设备的标准系统配对；按手机原安装包哈希核对并卸载两个准确实验包；600000ms显示超时/自动旋转1/方向0未改变。原M6恢复仅原app0 226扇区和已实证差异NVS 0x9000/0xa000，独立全16MiB/21块校验通过，正常启动 fresh board-info mapped=true/16MiB；正式8765 PID33428 HTTP200，未改正式服务、中兴、社交APP。完整匿名证据仅本地。

## 额外事件诊断，不降低严格标准
Android公开 [MotionEvent 文档](https://developer.android.com/reference/android/view/MotionEvent#ACTION_HOVER_ENTER) 定义 hover enter/exit 为指针进入/离开窗口或悬停条件改变的非触屏回调；离开也可能随后出现按下，不能一律视为无风险。旧观察器将所有非MOVE/HOVER_MOVE鼠标行为归并unclassified，因此本次额外事件可能是hover，但没有证据可判定，绝不事后分类。
- 新 NeutralCategories 只在原本记录unknown的分支同步统计准确hover_enter/hover_exit、scroll、key、other_mouse、other_source及匿名鼠标来源切换次数。仅临时内存比较当前鼠标设备ID，永不输出ID、坐标、原始按键或事件内容；原unknown aggregate与epoch严格保留，即便hover分项也不变成正向移动或通过原strict gate。按钮、触控、非鼠标/虚拟输入继续原保守分类。
- 同样DUMP权限+shell UID2000的固定只读/categories（无任意投影、查询、写入），返回同实例nonce、epoch及匿名分项，单独读不消耗原/state序号。离线parser strict schema、同epoch/nonce/aggregate且2s内才可解释类别；诊断始终 strict_receipt_eligible=false、execution_authorized=false。无需放宽原控制器或权限。
- 新观察器APK 0.2 diagnostic 已实际离线官方编译/签名、v2/v3、权限清单、签名篡改拒绝、DEX三文件及实际DEX categories→旧unknown路径链接确认，16588字节，SHA及证书仅本地验证文件。未安装，也未改变旧真机已验证 v1 SHA pin。新APK真实UID保护与类别回调仍待最终现场测试，不可直接替旧版授权。
- board_receipt 只表示同步固件命令回执种类或 unavailable / not_attempted；status=unknown、native_receipt仍独立。匿名trace区分 execute_receipt_dispatched/unknown/rejected/unavailable，SDK接受/动作不是android回执，迟到事后诊断另存，不触发重发。

## 三轮审计
1. 正常：Java纯状态/分项6类、匿名设备变化、总量一致；Python同epoch正例，分项诊断独立，实际DEX链接，原gate保守不变；同步firmware receipt 与native结果分离的回归。
2. 边界：源ID改变、额外scroll/key/other、非法总量、wrong nonce/epoch、迟到/未来、饱和均不产验收授权；仍有额外事件即原严格判定失败，未知或不确定不重试。新类别观察器无法偷用旧SHA做真实执行。
3. 找漏洞：故意构造hover字段等于1不允许通过严格证据，原unknown始终保留，provider固定路径与UID同等要求；未扩大可访问数据至其他应用，无输入/网络，仅类别计数。M54专项153通过；上一阶段真实全量1437（1435过2跳过），本轮改变只在中性独立观测及回执输出，相关专项再验证。没有再操作手机、再烧固件。

## 后续最小现场
未来如需要认证C1严格事件：新诊断APK先证明安装哈希、UID边界、前台零基线；首次真实正向动作取得类别合理与来源同一的对应证据。未有新类别真实样本前，hover也不直接放行。C1已证明标准BLE发现、认证及实际移动，未证严格纯事件证据；C2点击/长按、C3滑动、C4键盘字符、C5中文IME、C6导航等仍须各自标准中性实证，不能把单次标准鼠标移动等同手机触屏或任意输入能力。
