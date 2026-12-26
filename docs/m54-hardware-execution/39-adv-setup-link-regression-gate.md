# M54-C1 实际 setup 接线缺口及最终链接调用链审计

## 实际发现及已恢复原板

用户同意集中实验。vivo标准安装、3个新的真实复合读取时延250–313ms全部通过；同原板M6/完整原始备份校验和新广告候选925,696B精确写入、候选分块与边界外验证均通过，正常启动。**但新boot只读实际广告诊断配置 `adv_rc/rsp_rc/adv_status/rsp_status` 全部未请求哨兵INT32_MIN，starts=0，inactive。** 未要求用户按BOOT，BLE windows/connect/auth、HID actions/SDK调用保持0；真实普通BLE扫描与指针均未启动。源代码复核显示上一次`configurePointerAdvertising`函数虽然已定义并静态测试检查到它，但实际`setup()`仍走旧`advertising->setAppearance/addServiceUUID`初始化分支；因此优化路径从未被实际调用。这是确定的代码接线遗漏，不是设备、SDK返回失败或权限导致。旧候选实际ELF亦找不到`advGap`与raw config函数，被链接器移除；静态测试只检查函数存在，未覆盖它是否从setup入口被调用。本轮不再刷。

精确卸载唯一观察器实验包，vivo600000ms与旋转1/0保持，双机独立ADB在线。回滚同一板经完整校验，精确226扇区及真实唯一变化NVS 0x9000，ROM原全片16MiB+独立边界21检查全匹配；实际fresh M6 board-info completed、mapped=true、16MB，正式8765 HTTP200/同PID33428不变。中兴未操作，无实际HID或社交场景。

## 修复与实际二进制证据

- 实际`setup()`中pointer条件编译分支明确调用`configurePointerAdvertising()`，键盘分支保留原wrapper。新`configure...`配置不广播；先注册真实SDK `BLEDevice::setCustomGapHandler(advGap)`，再调用两路原生raw config，记录同步返回及异步GAP回调。`loop()`只有标准物理released边沿、配置两项同步/异步成功、原30秒期限及原安全门同时满足才申请start；start、stop完成回调继续独立诊断，连不上/超时不会发HID。现有安全策略、固定报告及两段物理许可不变。
- 强化静态源回归：从实际`setup()`体中严格匹配pointer分支调用、键盘替代分支，检查配置函数注册callback/两raw config且无start、真实物理`loop()`分支的配置门/start调用和期限、连接callback物理期限复查，不能仅通过搜索独立函数定义而误认已接线。
- 新增 `tools/check_bench_adv_link.py` **实际候选ELF烧录前必跑门**，直接委托工具链objdump/nm。从实际链接后的setup体证明调用`BLEDevice::setCustomGapHandler`、`esp_ble_gap_config_adv_data_raw`(11B)、`esp_ble_gap_config_scan_rsp_data_raw`(25B)，且不再调用旧wrapper；检查Xtensa实际注册调用前传入a10的ELF literal字节与`advGap`链接符号地址一致。再验证官方SDK setter实际写入的callback storage与GAP dispatch函数中取出并间接调用的同一storage相同。实际loop具有`esp_ble_gap_start_advertising`、`stopPointerAdvertising`及其内`esp_ble_gap_stop_advertising`的链接调用；源正常/边界状态回归支撑其物理门。编译器ABI若改变使门无法证明，应人工审计更新该门而不是跳过。这个脚本不读任何实物、不写ROM或外发。
- 真实差分验证：旧失效ELF实际拒绝（缺失链接callback）；修复后的真实pointer ELF全链通过：setup报 11B/25B，callback pointer与SDK dispatch storage完全匹配，loop的start/stop实际链接均真，输出hardware_verified=false。以现有固件实际二进制验证而不是只有SHA或编译成功即认定。3项新增工具回归：缺任一raw config调用、callback pointer错、SDK转调错都拒绝。累计M54 142/142及C++ host测试通过；三目标从实际源码重新完整构建通过。原M6 SHA保持原 `F05A1B639A799E3F60DD6BC937ACC2B1C83D930F1C7192717473831AB3BDE471`。新实际pointer候选922,688B（226扇区），SHA256 `0D97E7AF30444B4E36D00EAE127B7B710D531EE80238F3F89C1ED9E621BC97DE`、新键盘bench923,264B。新镜像保存在本机独立构建目录，不使用旧226候选内容。

## 三轮审计与唯一下一真实测试

正常：实际setup→真实SDK配置调用→实际登记回调地址→SDK实际转调→物理窗口配置门→实际start/stop链接→只读诊断全链审计通过；旧固件二进制明确拒绝。边界：config状态未见/失败不启动、start/stop即时及异步失败/超时不冒充成功、迟到回调不打开物理窗口、重复stop不循环，使用既有原生有限读取及独立试验授权，失败不重放。主动找漏洞：只检查定义不能过新真实链接门，旧wrapper、错函数地址、SDK不转调均阻断；配置阶段绝不启动广播，未授权连接/超物理期限拒绝，不变更SC_BOND、正常配对安全。当前唯一尚需真实的是按文档38一次集中启动验证两项**真实GAP配置回执**、物理窗口后真实start回执与标准发现/认证，然后同一boot/serial开放两次独立物理观察/执行与手机实际mouse-like事件；若配置未就绪绝不请用户按键，不再重复已验软件、普通UID、旧键盘、12次时延或无意义测试。用户尚未授权本次修复后复刷，故此轮只完成离线编译与链接闭环。
