# 13 M54-B 独立固件台架与 C/D 软件边界
当前固件分两独立环境：原 esp32s3_n16r8（M6）保留源代码；esp32s3_bench_n16r8 新增编译目标。本机实际 PlatformIO Espressif32 6.9.0 + Arduino-ESP32 2.0.17、S3 N16R8 16MB 配置，两目标成功编译；bench RAM 44844 bytes，app footprint 约916KB，数值以最终 build log 为准。设备实体 COM4/M6/16MB 仅来自此前只读握手记录，未在本阶段接入。SDK路径含中文导致 xtensa 无法读取，隔离临时 ASCII 盘符解决；改用公开 SDK GATT callback 读取连接接口，不访问私有函数。未刷板。

## 严格边界
第一版只在用户指定的本地中立页面、正常配对、明确实体按钮同意后发送单次固定 F8 标准 keyboard 探测；没有通用输入、鼠标轨迹、触摸坐标、文本、密码或平台动作，不能认证任何生产能力。BLE secure-connections bonding + 加密、无屏 Just Works 不代表 MITM 防护或物理手机身份证明，所以必须现场人工核对实际配对、前台测试页，禁止多客户端/无人值守。板上电不广播，实体按钮开启30秒配对，认证后第二次按钮确认5秒内一次准备，最多1.5秒板端期限、主机上界检查；取消失链或未知状态不重试。正常情况下发送后计划35ms release 尝试，任务看门狗不可用则不允许配对；实际释放、系统处理及停机仍须台架验证。SDK调用仅证明本地报告提交尝试，始终 certified=false，未知不可当成已收到键盘事件。固定报告 F8 若 Android未映射不得换键冒充通过。

- 主机握手 phoneflow/device/bench_handshake.py 与独立 tools/bench_probe.py，生产不调用、无自动端口扫描、不启动配对。用户确认隔离页及准确板唯一编号后方可手动使用；CLI 不接受文本/键码。
- 中立页面 firmware/bench-key-test.html 记录固定F8的真实 keydown/up，不联网、不采集其他键/内容。
- M54-A simulation ContractSession、BenchGate C++台架单元与 fake exchange 测试分别覆盖主机和板端期限、旧身份、重复、取消、unknown；未编造真实链路结果。
- 生产能力目录 phoneflow/device/hardware_capabilities.py 明确微信/抖音/小红书及独立编辑/锁屏条件所需能力，全部 unverified；硬件生产入口继续拒绝写入，兼容模式可用。当前没有认证触屏/中文/正常解锁，因此不向生产适配器接入固定测试键。保留 M53 业务所有旧接口和授权、人工让权。平台 raw 兼容动作在真正 HID能力逐项验证后迁移至对应端口，不能通过错误假设实现。

## 现场前置与安全回滚（另需协调）
1. 明确唯一原板 COM4 及实际S3/N16R8识别、原M6 board-info与供电/USB到PC连线；BLE无需手机连USB。关闭本项目串口监听但不影响用户其他业务。读板信息或进正常Bootloader前先取得明确操作窗口。
2. 进行完整16MB flash只读备份、核验字节数/hash，检查安全状态/芯片/flash_id并验证与原M6编译产物及实际分区匹配；备份保留在本机私有目录，不公开、不解析其中私人信息。无法取得完整备份或安全状态不能证明可恢复则停止，禁止擦除。只在明确既有分区/bootloader兼容时进行小范围可逆app写入；非必要分区/NVS不要触碰。回滚需恢复原App与原配置并验证M6 info/程序，禁止盲用全量写覆盖已变化的用户数据。
3. 用户在测试手机正常蓝牙设置配对，在中立页面前台观察（确认准确目标），随后按板键明确允许本次单探测。执行一次标准键，核对真实页面按下和释放、无外发；不支持则记录待修，不用其他应用/键替代。
4. 不明回执、主动停止和断链时无追加动作，恢复原手机前台及原M6板；无真实样本不实测平台、触屏、中文、账号或多机。
5. 后续 C/D 必须由现场证明输入设备真实分类、触摸/IME等各能力；每个可验证能力才能单独认证，当前生产未认证逻辑不可被bench回执或浏览器变量开启。

官方依据：[Espressif BLE HID demo](https://github.com/espressif/esp-idf/tree/master/examples/bluetooth/bluedroid/ble/ble_hid_device_demo)、[ESP32-S3 BLE SMP](https://docs.espressif.com/projects/esp-idf/en/stable/esp32s3/api-guides/ble/smp.html)，本机 pinned BLEHIDDevice/BLESecurity/BLEDevice/BLEServer 源码；Android 触摸、键盘与IME依据见 04。