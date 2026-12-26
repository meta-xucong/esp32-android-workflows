# M54-C1 已配对实机执行前的只读时延分解与宿主优化

## 已真实证实
- 正规Android10公开 createBond 单次请求：用户点准确实验按钮后 Android BONDED_SYSTEM，板同boot实际 connects=1、enc_requests=1/result0、auth_events=1/auth_ok=1、auth_mode=9、auth_fail=0、无拒绝/断线。无隐藏配对、实际安全认证通过；不再重复RF/配对测试。
- 随后原生观察已通过，独立执行物理按放也完成（raw/stable各6 press/release、attempt_mode=execute、attempt_state=complete、reason=armed），最终 not_dispatched、execute_attempted=false、native_receipt=not_attempted。板 state=rejected，HID SDK calls/actions=0。原生前台/亮屏/非安全锁/零计数仍通过，连接正常，没有发生真实指针动作，不等同C1最终验收成功。
- 源码 not_dispatched 只在 PREPARE 成功后两个保守边界返回：ACK后剩余整个arm不足准备窗600ms+100ms余量，或者最终原生快照完成后超过准备窗减100ms余量。旧日志未记录二者的具体时序，无法倒推唯一根因。未重放，不恢复旧物理授权。

## 只读分解（真实vivo、同boot同已配对候选，绝无BEGIN/PREPARE/EXECUTE）
1. 原ADB每次新进程，16组15成功/1串口read timeout约1078ms。单次前原生329–422ms、中位375ms；串口成功0–16ms、中位15ms；最后原生343–407ms；串口+最后原生343–422ms、中位391ms。常态仍可通过500ms窗口，但裕量短，偶发延时不能保证。
2. 新Android标准 adb -t 精确transport shell -T持久只读，16组14成功/2串口只读超时1062/1094ms（没有隐藏失败）。原生265–313ms、中位297ms；串口+最后原生265–328ms、中位297ms。中位减少约94ms，正常最大样本减少94ms，仍有串口偶发超时、不承诺每次成功。
3. 真实同一原生连续有限门12样本全部低于500ms（281–422ms），continuity_verified=false、execution_authorized=false。保持设备身份证据、零事件和前台；未触碰其他应用/设备。

## 仅宿主改动
- 新 FixedNativeShell 固定标准无PTY ADB命令，不接受任意命令或用户内容：每次读取前后物理serial及只读原生Provider，加独立随机末标记，严格4行ASCII固定边界；串行一次请求、每次nonce唯一，超时/EOF/错误帧/过长/多余行/进程退出立即关闭自己的子进程，不回退到其他设备或重发查询。原APK摘要/身份仍需真实verify_install，实际native nonce/serial/sequence/epoch/时间、可见/零计数 gate 不变，终态仍核实APK绑定。有限观测不夸大成连续性。
- 实际 CLI 中性Vivo控制器显式启用 persistent=True；既有测试注入runner路径仅保留单进程模拟兼容，不改变正式服务。当前工作台未改，固件未改、未烧录、APK未装卸。
- probe匿名时序trace仅阶段和毫秒，不包含地址/board/session/nonce/命令/内容。实际两种拒绝分别标not_dispatched_arm_budget或not_dispatched_prepared_window，以及前后info/prepare/execute guard耗时；成功尝试仍unknown直到独立native receipt。保留600ms准备窗、100ms余量、5s独立实体授权及原所有状态门，不放宽、不重放。

## 三轮审计
- 正常：真实固定管道和相关末标记有效；实际设备身份/零前台仍读回；模拟以实测328ms正常末次采样通过、510ms必须拒绝。新增匿名trace在两种拒绝均能明确阶段。
- 边界：子进程启动/EOF/超时，错误或重复标记、额外/超长/截断行、旧nonce、epoch/foreground/zero变化均拒绝并关闭唯一子进程。未发送或未知动作不能重试。偶发串口超时依然按原逻辑拒绝；不更改USB驱动、共享ADB server、不探测其它设备。
- 主动找漏洞：固定命令不接受外部shell输入；无动态路径、命令注入、外部记录内容；真实管道测试绑定唯一transport并拒绝五种坏帧，重复nonce阻塞。匿名诊断不包含任何凭据，旧原生安全门和执行预算不变。现有M54专项149通过，新增持久子进程启动失败绝不退回普通读取负例。

## 剩余一步
目前同boot、已配对、Android两个本地实验包保持，旧执行授权已过期不可复用。未来用户方便时，先正常确保专用vivo中性观察器亮屏前台、零基线及新鲜持久读；复用已真实成立的配对，只在仍同boot且已认证时不重复配对、无需再烧录。既有固件/宿主契约要求重新开启两段独立观察/执行；旧观察未能直接作为新试验的许可，不能降低实体授权。准备好真实ready才各请求一次物理BOOT。单次固定无按钮相对指针独立native正证据为唯一剩余验收，零动作或未知不重放。完成后按安全原M6整片恢复及实验包卸载。
