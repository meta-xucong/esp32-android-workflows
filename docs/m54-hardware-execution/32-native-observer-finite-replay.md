# M54-C1 Native 有限证据接入及控制器离线回放

承接文档30/31的已签APK及vivo真实生命周期观测。此处开发仅限观察器证据解析及模拟控制器，不读取手机、不接ESP32/ROM、不刷写、不启社交软件、不提交线上动作。原生观测仍 **continuity_verified=0**，不是连续无盲区证明，也不是送达或物理来源证明。

## 准入合同与接入

- [bench_native_replay.py](../../phoneflow/device/bench_native_replay.py) 独立于网页的 LabTarget/VisibilitySample。`NativeLabTarget` 精确绑定预期实体、输运生命周期不透明标识、独立native nonce、固定包名、文档30实际APK SHA256/签名证书摘要。回放envelope内设备身份开始/结束均须匹配且输运生命周期不变化。此处仅检查传入的模拟资料一致，**未实现可信实时设备/包身份采集器，不把外部声明或文件内容视为真正认证**；当前只允许该已知签名APK，如另一次构建需另外审核并更新绑定，不能任意接受新摘要。源码只含公开测试证书摘要、不含真实设备ID/真实nonce。
- 精确解析固定shell Provider唯一 `Row: 0` 20字段顺序、版本1/source_kind native_lab_prototype、32hex非零nonce、严格数字范围/0或1、zero与五计数一致。空结果、多行、额外或错序字段、溢出、伪造continuity=1均拒绝；不会转换为网页或通用可执行样本。raw最多1024，避免回放输入伪装命令或私有信息。
- 同一尝试要求回调注册、亮屏/前台/可见/非安全锁、全部计数零；序号严格+1、设备单调时间严格递增、epoch保持相同。宿主起止时间非倒退且当前样本从开始至使用≤1秒；采样起止不得重叠，后一次结束距前一次结束≤2秒；native时间增量与宿主前后请求区间交叉验证，50ms容差只用于拒绝不合理样本，不制造连续性。任何gap/焦点/熄屏/nonce/序号/epoch/绑定变化永久锁死该对象；任何不完整数据、额外计数、重新进入仍需新对象及独立许可。只读观察不能回放动作、重试发送或增加硬件时间窗。
- [bench_probe.py](../../tools/bench_probe.py) 引入 `preview_native_observation` 仅接受固定有限NativeReplayFrame tuple（1–600）、无串口/回调/设备控制参数，输出 `observed_finite` 或 `blocked`，始终 `continuity_verified=False, execution_authorized=False`。`NativeReplayGate` 的 `__call__` 无条件拒绝物理执行；直接传给既有`run_neutral_session`，在第一次串口调用前锁死，原真实pointer CLI仍disabled。现有硬件B及只读诊断无变化。
- 专项测试由既有**纯模拟** SessionFixture在真实控制器各hook处消费NativeReplayGate.inspect的有限样本，严格区分测试模拟交换。模拟途中observe/execute-ready/prepare/execute阶段丢焦取消，不发送任何实际报告，不重放；稳定正常回放最多一个模拟execute，unknown依然不是送达。真实观察中281–437ms、中位360ms的预算进入模拟（360ms/次），不延长真实firmware 600ms prepare或独立物理按放5秒授权。真实回放仅提供时序可行性分析，不允许运行物理试验。

## 三轮审计

- 正常：12个严格连续编号的有限原生快照可按新target稳定解析，精确记录时间和epoch；模拟完整单会话控制器保持两次独立实体授权及单次命令的既有语义，回放结果不授权、不证明真实接收。
- 边界：空、错误字段、错设备/输运/证书/nonce、切后台、锁屏、非零计数、样本超时/间断/重复/倒退/native时间不匹配、恢复后epoch变化均退避且永久锁死，错误的执行点不会发送。非本类型frame在读取属性之前拒绝。所有真实live执行入口继续关闭。
- 主动找漏洞：强行标continuity=true，替换APK、伪造zero、错误包、重复body、直接把gate交给控制器、假类型、重放、不正确的数字或过大值均不能打开真动作。虽然回放可以伪造一致的有限字段，它没有执行能力、不能输出认证样本；没有把 `source_kind` 作为信任凭据。未在本轮改变网络或任何权限。

## 尚缺的合法最小真实验证

普通非shell UID访问保护目前已做清单、Binder UID2000、精确URI及真实shell错误路径7项验证，尚未独立实证普通应用的拒绝。下一次只有用户单独授权安装才准备隔离、无网络/无输入权限的普通UID测试APK，固定 `<queries><provider>` 声明确保Android包可见性不被误当成拒绝，唯一操作为自有实验包固定URI查询，结果只显示`SecurityException/Provider not found/Unexpected success`三种分类；除明确SecurityException之外不算访问控制已验证。不要使用root、调试run-as绕过普通UID，不读取其他应用数据，不抓取设备原始输入或凭据，卸载准确两个实验包并恢复设置。这个项目后续需重新审核其独立签名和源码，不在本轮安装。

若后续真实连续性可靠证明仍无法建立，只允许有限只读状态诊断，C1保持未认证/无执行。任何实际指针动作需真实绑定相同物理设备与正常授权BLE链路、连续无失效证据及一次独立实体许可，不能用现有回放替代。下一步先完成host实际只读身份/安装签名及采样的独立审计与可信连续证据设计，再决定是否能依法、可靠、守住短期物理授权条件地做单次中性台架；不可为完成率放宽门限。

## 实际回归结果

新增7专项全部通过，累计M54专项120/120。Windows全量1409项（1406通过、2既有环境跳过、1既有Console Access测试Git Bash子进程超过8秒而报TimeoutExpired；479.058秒）。不将这一运行声明为全绿；仅重跑同一旧用例 	est_console_access.ScreenTests.test_shell_reads_each_digit_and_stops_on_focus_change，独立通过（10.816秒，内部多次shell调用），无产品或超时设置变更。所有新增Native回放用例最终单独复跑通过。源码ZIP净化构建、142篇文档/45动作/34流程/87步/16预设、6 parts/71 merged/3 fleet/0真实设备调用验收均通过；源码候选00753d5，不含签名密钥、本地APK、真实设备ID或实验日志。
