# M54-C1 BLE 广告最小确定修复与集中台架下一轮

## 本轮真实证据（已安全恢复）

用户已授权继续中性台架。重复之前工作只做当前必要三样本（281–359ms通过），以前一次已验证的准确226扇区候选再次严格全片独立核验、精确写、候选和范围外验证、同板新boot正常启动。专用vivo已无旧测试bond。第一次用户确实完成新的BOOT按放：raw/stable press/release各1、edges2、同boot windows1；然而接下来的正常Vivo搜索未看到准确 `PhoneFlow Bench Pointer`，匿名connect/auth/security计数全0，HID动作/SDK调用全0。由于没有GATT连接，不能说是认证或输入失败。第二次新标准搜索 `discovering=true` 先启动后等待新按键，180秒没有第二次板侧边沿（用户晚到确认不能替代板事件）；没有重试第三次、没有任何HID输入。最终准确实验包卸载，原vivo600000ms/旋转1、0不变，两机依旧独立ADB在线。精确恢复原app0 226扇区及唯一实际变化NVS 0x9000，独立ROM全16MiB+两边界段21检查全部匹配，原M6正常启动、mapped=true/16MB、正式8765 HTTP200进程不变。不存在运行中的测试固件。

## 原因层级与SDK确证缺口

- 对照旧C1曾实际配对的 `f77bc49` 与新诊断 `6eccbbd`：广播调用、Appearance、UUID、名字、30秒物理窗口及SC_BOND/IO_CAP_NONE/16字节密钥配置未变。主要新添匿名诊断和异常认证处理在连接之后；已观测的connect=0不支持把认证回调当本次故障。不能排除SDK时序、Android扫描行为或未核查的RF问题，旧成功亦不代表每次发现稳定。
- 已安装官方Arduino-ESP32 2.0.17（ESP-IDF4.4.x）`BLEDevice.cpp::startAdvertising()` 返回void，内部 `BLEAdvertising.cpp::start()` 调用 `esp_ble_gap_config_adv_data`、可选scan response、`esp_ble_gap_start_advertising`，仅内部日志即时错误；未等待两个数据config完成再开始，GAP data/start/stop完成事件内部未用来授权。旧 `windows` 在wrapper调用前递增，证明实体窗口而非SDK广播成功。
- SDK默认legacy广告带Name/TX power，另加Flags、16bit HID Service UUID和Appearance。23字符标准名称占25B，Flags3B、HID UUID4B、Appearance4B，TX power另占3B，合计至少39B，大于legacy单包31B；SDK可能截断/省略字段。本次没有RF抓包或SDK旧回执，不能声称这一潜在容量缺口已证实是此次发现失败的唯一根因。
- 参考 [Espressif GAP BLE API](https://docs.espressif.com/projects/esp-idf/en/v4.4.5/esp32/api-reference/bluetooth/esp_gap_ble.html) 的raw数据配置与真实 completion callback；实际SDK头/源 `BLEAdvertising.cpp`, `BLEDevice.cpp`, `esp_gap_ble_api.h` 已核对并与本机工具链编译通过。

## 最小修复（仅 pointer bench，标准外设，不伪装）

`PhoneFlowBench.cpp` pointer条件编译路径使用SDK正常legacy advertising raw API：广播11B（Flags 0x06、Complete 16bit Service UUID 0x1812、HID Mouse Appearance 0x03c2），独立Scan Response 25B（Complete Local Name，完整23字符 `PhoneFlow Bench Pointer`），静态31B上限；无额外身份、厂商数据或网络。启动时只config、不广播；SDK两个即时config结果及两个对应GAP完成结果均成功才允许实体按放打开原有30秒窗口。直接SDK start/stop记录即时返回及真实GAP完成状态。窗口超时不因延迟回调重开，若晚到的成功start必须停广告；同一start只尝试一次stop，失败/未知不循环重试、不重新授予配对，保留正常物理复位/诊断路线。连接回调亦直接以原30秒原子deadline复查窗口（不是只依赖主循环清旗动作），配对仍需现有物理窗口、合法单连接、标准系统安全协商、SC_BOND等原约束，无自动广告、无任意输入、无社交功能。

`BenchAdvDiag.h`、`BenchWire.h`、`bench_serial.py`、`bench_ble_diag.py`、`bench_probe.py --diagnose-adv` 新增同board/boot/generation/query严格关联的只读SDK真实阶段记录，`adv_rc/rsp_rc`即时返回、`adv_status/rsp_status`完成事件、`start_rc/status`、`stop_rc/status`、start/stop计数与pending、active。`-2147483648`明确事件未见，`active=true`只表SDK报告start完成成功，不等于真实RF帧或手机已发现；诊断不能作任何动作/认证凭证。既有F8键盘广告逻辑不改，M6业务固件不包含本实验逻辑。保留原合法30秒配对窗与5秒arm/600ms准备门，任何标准认证不放宽。

## 后续集中一次真机（另行授权）

不要为诊断反复刷回/刷入。先用已验证的软件构建与精确实际镜像范围做一次写前原片独立全校验，候选确切扇区写后独立ROM验证和范围外全覆盖，一次启动。下一轮先只读 `--inspect`/`--diagnose-adv`：两项config即时及GAP回执0、starts0且inactive，才启动手机正常标准搜索与等待。若任一配置失败/缺回执，**不让用户按**，保留匿名真实证据并恢复。手机优先提前标准扫描、核对`discovering=true`，使用同一板串口打开的`SerialBenchExchange`等待新的物理窗口：

1. **BOOT 第1次**：真实物理按放开启正常配对。立即读`adv`确认start即时返回与实际GAP完成；有SDK错误直接定位，不把window1冒充广播。若SDK启动成功但Vivo仍看不到完整名称，只做这次窗口中的正常可观察发现证据（必要时准确、独立、授权的BLE接收扫描只看该测试外设/标准0x1812服务；不扫集附近个人设备）。手机发现后标准配对，保存原匿名connect/auth结果，不要求用户额外操手机或重复旧配对诊断。OEM旧bond只清除准确实验外设。
2. 配对成功后仍同一固件boot与打开的serial exchange，返回准确已签名Native Observer可见页面；只做实际入口中3项有限新鲜时延/零基线，不重复前次12项时延、普通UID检查、旋转/熄屏或键盘验收。若需要，提前把上述操作组织在一个会话内；无需关闭或重开串口。原 `run_native_vivo_once` 支持传入同一 `SerialBenchExchange`，观察与执行后续都沿用它。
3. **BOOT 第2次**：该同一真实boot内既有`BenchAttempt::Observe`物理许可自然过期，只读观察不发报告。虽然以前硬件边沿已实验成功，但当前固件合约的`lastObservedSession`必须在本boot真实观察后才能进入新的执行attempt；不能借用配对BOOT或上一版的过期session，不删除该独立授权门。
4. **BOOT 第3次**：在真实execute READY之后按放，且现有实时native有限状态/短期准备时限均满足，才允许唯一固定无按钮相对移动。Board SDK回执与手机实际native计数分开；丢回执不重发，证据缺失即不宣称成功。无需用户重复发消息、点手机或额外测试键盘。如果任一阶段必要证据不具备，保持安全停止；在当前用户可配合且尚未有动作的连续窗口内先用只读诊断确定原因，不为每个小等待立即重复刷写。最终一次精确回滚M6及确定卸载观察器，恢复原状态。

## 审计与验收界线

正常：完整原名与标准HID服务分别适合legacy包，config/start/stop分别有两层证据，物理按放后才申请广播，配对与输入原合约不变。边界：config即时/异步失败、start/stop失败或延迟、超时、断连、已连接与重复实体窗口都保持原物理/安全门，停止申请不循环；诊断阶段明确未见、不假设成功。主动找漏洞：ADV数据无自定义身份、诊断严格匿名/关联/不能伪造命令，标准场景不涉及平台检测；尚未证明真实RF发现，不能声称根因已解决，不启动真实设备。离线139项M54专项全过及C++ host测试通过，最终三固件在所有修改后增量重建均通过：新pointer候选922,240B (226扇区)，SHA256 `94CAF615D822F8D7CCA1B8779FF3E259D59EE2DFEA272906D834E2762C913388`；键盘bench923,264B，SHA256 `199E046AA629277F9821F240BC555E1410552896197C43C88984084D57E04EBB`；原M6 293,776B，SHA256 `F05A1B639A799E3F60DD6BC937ACC2B1C83D930F1C7192717473831AB3BDE471` 与原完全一致。下次必须按新镜像字节重新制作精确226范围恢复与独立校验材料，不能复用此前226候选镜像。当前原板M6已完整恢复，未继续刷写或装机。
