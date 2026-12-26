# 17 M54-B 第三轮实际按键未捕获与观察先行

## 真实边界证据

2026-12-25 第三轮：候选关联协议正常启动、连续 fresh info 同原板/boot；机主完成正常蓝牙配对，两次 paired=true/idle。中性页面可用且明确0/0。宿主实际窗口本机记录为21:03:06—21:04:07，其间无坏帧，但未观察到任何 physical arm；机主确认曾按实体 BOOT，实际按下时刻/持续时间没有独立证据。21:04:14 fresh info 同boot、paired=true、idle、session=0。因此没有 prepare/execute，也未发F8。5秒 arm 过期保留非零 session；单纯超时不能解释零 session，但无法排除用户按键在有效观察之外、40ms稳定边沿不足、采样间隙或配对瞬时状态影响。没有新增 coredump；不宣称精确根因。

临时单页关闭，原 app0 224 扇区及候选实际改变的NVS 0x9000/0xa000 两扇区精准复原；完整16MiB实际设备摘要与原备份完全一致，正常启动 M6 fresh info 成功。正式服务未改。真实日志/备份/身份仅本机私有。

## 三轮修复

1. 正常：GPIO0 以 Arduino ESP32 标准 attachInterrupt CHANGE 统计原始物理边沿，ISR只累积计数及最近边沿时间，不产生授权，不产生按键或配对。稳定轮询去抖提取为 BenchButton，保留双边40ms、冷启动须先观察稳定释放、按住不重复、回卷安全。增加关联只读 v2 diag，报告单调 uptime、raw/stable按放计数、最近变化、IRQ边沿数、门控结果、查询次数及同板身份。没有捕获键盘文字、坐标、聊天或个人信息。
2. 边界：先单独用 --observe-button（仅初始化板侧观察尝试并查询诊断，绝不 prepare/execute）要求一次稳定按放；报告实际物理边沿、是否进入 arm，并等待该 arm 按原5秒自然过期。若只IRQ边沿，无稳定按放，标 not_observed；如门控未授权，grant_observed=false。缺失或重启不冒充成功。观察与动作等待各有180秒宿主窗口；固件 arm 5秒、prepare上限1.5秒不变。
3. 主动找漏洞：执行工具必须显式提供本轮观察的 boot/已过期 session，fresh info 要同板同boot、同旧session、paired=true、rejected，再请机主第二次实体 press/release；只有板侧显式 begin execute 后、同一有效 attempt 内的完整新稳定按放产生新 session，才可一次原子 prepare/execute。开始时要求 polled raw/stable 均释放、GPIO 实际高电平且最近40ms无 IRQ 边沿；held-at-begin 或弹跳/短脉冲不启动尝试。板必须就本次随机 query 回显 attempt ID/mode/waiting/attempt_ready 才提示用户按键。观察 attempt 模式即使产生物理 arm，固件也硬拒绝 prepare/execute；失链立即使任何等待 attempt 过期。禁止观察结果替代第二次物理授权；无动作或未知回执不重试。诊断 schema 固定，计数 uint32、query关联，超长/不正确诊断不变成授权/动作回执。重复按放、重启、意外动作状态及跨设备拒绝。IRQ不改变稳定判定，因此不会用短脉冲或伪边沿降低授权。

## 下轮现场顺序（仅在机主另行授权后）

- 先确认原片及完整备份匹配；本轮新固件大小920656B，向上对齐921600B，**225扇区**，目标0x10000—0xf0fff。必须新建精确候选/回滚段，不得沿用上一轮224扇区文件。完成启动及正常手动配对后，先运行 tools.bench_probe --port COM4 --observe-button。操作者仅等待日志“observe only: physically press BOOT once now”，按下并释放一次。主机保存只读结果。
- 若 stable Press/Release 均+1且 grant_observed=true，等待状态 rejected；用户打开中立页面0/0。再次运行同一工具，传 --board [已确认板] --observed-boot [观察 boot] --observed-session [观察到且已过期的 session] --confirm-isolated-test-page。只有真正显示“physically press BOOT once now”才请机主再次按下并释放；单次固定F8。任一阶段不可用只报告，不发键，不当成通过。用户无需在两个阶段间重新刷板。
- 既有生产M6与正式服务始终不变，测试结束按确证的改动区域精准回滚、整片独立验证及fresh M6。手机测试配对由机主正常设置清理。不进入微信、抖音、小红书。仅真实中立页按下1次/释放1次可作为实际F8证据。

## 离线

C++ BenchButton/BenchWire/BenchGate原生断言通过（短脉冲、稳定双边、冷启动按住、wrap、非法query、过期）；专项41/41（完整只读观察、IRQ计数单独不授权、诊断schema与关联、重启、缺观察凭证在串口打开前拒绝）；两个实际 ESP32-S3 固件目标编译成功。新bench SHA256 2C006087283E481A11E0432435C50DF8FC71D15FD65A2E5E38442950CDE5B347，原M6 SHA256 F05A1B639A799E3F60DD6BC937ACC2B1C83D930F1C7192717473831AB3BDE471 保持一致。无生产前端变化，沿用上一轮93/93 UX、4/4 Sites和既有生产浏览器证据。新诊断未实机运行，不能认定GPIO具体根因或F8已完成。

补充 held-at-begin 专项：C++ 真实 BenchAttempt 禁止等待前按下后释放、无 fresh press 的 release、失链前按后释放、过期释放、重复 nonce；Observe 绝无 canExecute。宿主模拟板拒绝 begin 时不显示ready、不给输入；最大诊断帧（所有计数 uint32 极值、最长状态/原因）仍≤512B；为此缩短两个计数字段名 info_q/diag_q。

最终 Windows requirements-only 全量 1330项：1328通过、2既有环境跳过、0失败（220.151s）。早期与构建并行全量试验出现单个无设备 Git Bash 假shell用例8秒超时，独立复跑24/24通过；最终不与编译并行的整套回归通过，未改无关模块或放宽超时。
