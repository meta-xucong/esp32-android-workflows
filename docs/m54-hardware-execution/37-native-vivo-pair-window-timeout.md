# M54-C1 新诊断候选安全写回及配对物理窗口未触发

在文档36无COM真实复合时延预检通过、用户明确直接开测后，按授权仅进行可逆中性标准BLE实验。没有进入社交App或其他设备，不触中兴及正式服务。新候选 `E2E55FEE3BE9B24AAB988C0F78A774346E4A7409B3FDEC2773A16CB2868E5936` 实际922,624B，镜像头及官方image_info校验通过，补齐226扇区925,696B（0x10000–0xf1fff）；原始备份完整16MiB、SHA256与原基线一致。真实M6初始正常mapped、16MB、同设备ROM身份、安全字段和容量核对通过。

- 单一SDK ESP32-S3 ROM session先独立全片19段+app0独立2段共21项完整原片核验，通过后仅写226扇区精确候选范围，57.8秒，内部hash核验通过且留ROM。独立ROM分块比对候选2段925,696B及所有范围外完整覆盖匹配，正常reset；组件boot实际fresh info显示同一预期board、新boot、pointer bench idle/unpaired，匿名BLE诊断配对窗口/connect/auth计数全0、HID action/SDK上报计数全0，证明未自动执行。
- 对专用vivo准确测试外设 `PhoneFlow Bench Pointer` 的旧保存bond，在正常Bluetooth设置中核对名称、设备设置和系统“将取消与...配对”明确确认后仅解除此测试bond，不读其它设备、不改蓝牙认证或下载第三方APP。正常搜索页面准备就绪后，在同一串口读匿名BLE诊断，确认初始窗口数0并真实进入180秒READY，通知用户需要实体BOOT按放开启新的标准30秒配对窗口。整个实际等待至超时未观察到配对窗口，未启动下一搜索/连接步骤或HID尝试，没有对任何手机发送中性指针报告。末尾诊断同一boot、BLE windows/connects/auth全0，button raw/stable press/release/edges全0、session0、idle，HID actions/neutrals/sdk_calls/sdk_accepted全0。无法区分用户未按或实体按放未被物理采样，不将该结果判为指针、BLE认证或固件功能故障；必须另有真实物理事件才能继续。
- 立即卸载唯一观察器实验包、确认包不存在；vivo原timeout600000ms、旋转1/0保持不变，返回系统桌面。标准恢复原M6：再次单SDK ROM身份/容量/安全核对、当前候选独立2段全匹配；逐扇区核实实际仅NVS 0x9000变化（其余NVS/coredump无变化），只还原原app0 226扇区及该一原始NVS扇区，精确写后同连接独立全16MiB19段+app0 2段共21项原片全部匹配，正常硬件reset后fresh M6 board-info completed/mapped=true/16MB且正式8765 HTTP200、进程未替换；vivo和中兴均独立ADB在线，仅对vivo执行中性测试相关操作。没有残留测试固件或实验APK。

结论：真实新226范围ROM写、独立校验及还原可行；真实原生有限读取时序已在文档36通过；本轮未收到硬件配对许可，而非发生发送失败，标准实际配对、真实手机鼠标接收仍未验。无需重复软件/权限/旧键盘结果。下一次仅在能明确完成物理动作的窗口另行授权进行标准配对及单中性指针观察；切勿再次自动刷写或因无实际用户实体许可放宽认证。真实日志与全片数据保留本地私有目录、不公开、不上传。
