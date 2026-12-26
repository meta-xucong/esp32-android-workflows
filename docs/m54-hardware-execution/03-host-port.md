# 03 PC 端口与权限契约
拟抽象 DeviceSession(identity, binding_generation, mode, epoch, lease, stop, deadline, authorization)，InputPort(capabilities, execute(action), cancel, status)，ObservationPort(snapshot/layout/focus/keyboard/call/device_identity/physical_activity)。调用方只能得到绑定会话；业务层没有自选 transport。输入返回 Receipt(command_id, mode, board_id 或 null, device_id, state, failure, timestamp)，与原平台观察回执分离。mode ∈ hardware | adb_compat；默认按已明确配置，冻结于任务和 occurrence。未配置迁移为标识 ADB 兼容，绝不由设备错误触发切换。能力清单按 board固件+Android版本+已验手机 profile 持久，状态变化失效；unknown/不支持返回 typed `CapabilityUnavailable`，不尝试另一通路。授权/人工/来电/失去身份使用既有 Stop/Owner/Offline 语义，保留业务回执。主机不持手机等待模型。
|操作类别|hardware|adb_compat|
|---|---|---|
|读取当前已授权范围 UI/截图/设备状态|允许明确观察接口|同|
|应答已授权的 HID 点击/手势/按键/编辑|仅经认证能力；实际绑定后执行|既有 ADB 输入、许可不改变|
|am start、shell input/keyevent、wm dismiss-keyguard、sendevent、monkey、Unicode helper 写|拒绝作为硬件模式辅助输入|沿现存明确入口及权限，不增加任意 shell|
|只读 Java layout helper|审计隔离后的独立只读工件与入口|同|
|外发/平台变更|已有许可和原账本，未完成不能自动再发|同|
|未知调用/任意 shell 或模型直接调用|拒绝|拒绝业务绕行|
ADB 观察采用封闭操作目录，不接受调用方拼接脚本/任意 stdin、额外参数、更换设备、路径或执行命令。仅内部固定只读原语根据现有代码逐项审计；可执行文件/固定读脚本由可信发布路径，不允许模型提供。输入调用不得在工具失败时绕进观察 API。旧 shell 标识只能用来发现迁移点，不是权限白名单。运行时只做必要身份/授权/状态检查，避免每个步骤重复屏幕截图。计划只消耗实际领取预算；失败结果明确部分已做/未做/待复核，取消不会把已下发解释为没发生。

## Host 启动／停止和 API 约束
输入前检查顺序：服务端验证用户入口、既有设备/账号授权→冻结 profile mode 与 generation→设备/板可用性及能力→取得原 phone lease 和 board lease→人工/通话检查→提交端口动作。普通已验证连续动作不重复查询整个屏幕；若发生异常、失焦、权限变化或操作本身需要新证据，局部纠偏。收到停止后先禁止接受新动作，再取消端口占用、释放租约，保留已知结果。主机断连按硬件 timeout 与业务账本共同处理；任何已提交且状态未知的外发不得再次发送。
配置模型候选：每设备一个 mode、一个可空的 hardware_binding（只允许已登记的板 ID、受信目标身份、generation、capability_version）；有效能力表由主机根据认证记录产生，不允许浏览器指定 ready 或提供认证凭据。管理入口建议复用现有 console access 路由，读状态与设置模式分开；仅 stopped 状态可更新 mode，mutation 比较旧 generation，冲突返回需刷新而非覆盖。UI错误只展示分类 reason，不回传秘密或完整原始日志。切换模式/解绑后旧任务需要重新授权与重新建新 occurrence。没有独立外部用户入口，也没有扩张 Agent tool manifest。