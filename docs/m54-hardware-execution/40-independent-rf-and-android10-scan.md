# M54-C1 独立无线接收与 Android 10 BLE 定向发现

## 真实证据及缺口
- d46be90候选精确226扇区写入、候选范围和全部范围外校验成功；实际GAP raw ADV/scan response配置及异步回执四个0，BOOT窗口真实开始、结束回执各0。两次窗口后 starts=2/stops=2、active=false、connect/auth/HID actions均0。未配对、未发送输入。
- 第一个窗口 vivo 标准设置的 classic Discovering=true，但准确实验名未出现；GATT诊断仅系统UID的 filtered/forced-opportunistic 注册，不证明设置页正在主动BLE扫描。第二个物理窗口晚到，Windows适配器临时打开后官方 WinRT Active watcher 实际观察19个准确实验名称记录，证明RF有真实接收。旧捕获仅名称匹配/错误的推导地址，未记录独立广告类型；该记录的HID=0不证明UUID不存在。
- 根因明确到观察工具：实际本地 Arduino ESP32-S3 SDK 各内存配置均定义 CONFIG_ESP32S3_UNIVERSAL_MAC_ADDRESSES=2（蓝牙拥有universally administered MAC）、而候选配置 BLE_ADDR_TYPE_PUBLIC。官方 Espressif 文档的两地址配置 BLE 为 base MAC +1，四地址才为 +2；旧Windows目标地址推导使用了+2，导致不带名称的主广播无法命中。实际板地址只在本机私有测试构建注入，不进入源代码或文档。依据：[ESP32-S3 MAC address table](https://docs.espressif.com/projects/esp-idf/en/v5.0/esp32s3/api-reference/system/misc_system_api.html)。

## 最小离线实现
- android/bench-ble-scan 独立正规 Android API29 实验APK，固定编译注入准确本地测试板 BLE 地址，系统 ScanFilter 按该地址筛选，回调也先精确比地址，再读取其名称及标准HID UUID，计数，不保存其它外设信息/原始广告数据。不通过名称直接授权，不连接、不配对、不输入；地址只表示相关RF观察，非认证。
- Android10 官方 BluetoothLeScanner.startScan、低延时前台扫描180秒，一次实例，不重试；pause/关闭/超时/错误立即停止。仅 Bluetooth、Bluetooth Admin、Fine Location 权限，用户需按正常系统弹窗批准定位权限，且系统位置功能启用；不读取位置、网络、文件或其它APP。无provider/service/receiver，UI只显示请求状态和五个精确外设计数。Android ScanResult.getScanRecord可能合并广告和扫描响应，因此只报告名称、HID、legacy/connectable，不宣称原始帧类型。官方资料：[BluetoothLeScanner](https://developer.android.com/reference/android/bluetooth/le/BluetoothLeScanner)、[ScanResult](https://developer.android.com/reference/android/bluetooth/le/ScanResult)。
- tools/bench_rf_scan_windows.cs，官方 WinRT Active Watcher，同样仅准确地址匹配，分离主ADV、ScanResponse、其它类型及HID UUID、准确名/其他名称计数，不获取其它地址的广告属性，不记录地址。实际Framework csc.exe+官方Windows SDK WinMD编译通过。当前 Windows radio 已恢复 Off。
- 独立APK真实官方Build-tools 35.0.0生成12,492B，自签v2/v3及篡改拒绝、zipalign、DEX/二进制清单权限/实际ZIP等验收通过；证书及SHA256见本机私有包验签文件。离线测试Java计数及错误地址/无名称HID主广播/独立名称响应/非法地址，3项Python专项含6种权限、SDK、额外组件或备份安全漂移负例。实际编译通过，不宣称安装或无线扫描成功。

## 三轮审计
1. 正常：明确绑定用户授权的物理板，Windows与Android都只获取目标包，有名称和UUID分别统计。Android扫描请求被API接受不等于确实收到广告，Windows Started也不等于实际目标接收；只有精确地址回调才算目标接收正证据。
2. 边界：权限拒绝/位置Off/蓝牙Off、非API29、页面失焦、超时、系统ScanFailed均不自动更改设置、不连接或发键。窗口晚到或过期不复用授权，没有新实体事件不判断广告失败；Android合并record不能做ADV/SCAN_RSP断言。
3. 找漏洞：同名错误地址直接丢弃；外部传入Intent不改变编译绑定，不暴露地址或原始内容。权限面/组件面/ZIP/篡改均有验证；同地址RF不证明真实认证或可接收HID。整个APK没有输入/连接能力，仍需正常系统配对和此前独立物理许可。

## 下一次最少真实步骤（不重复刷）
候选当前同boot安全停止，已安装原中性观察器暂留。安装单一独立BLE扫描APK一次、按系统正常许可授权定位，必要时由用户正常打开位置，结束恢复其原值并卸载精确实验APK；核对专用vivo真实身份，不触其他手机。Windows临时打开蓝牙，启动新Watcher且Started；Android APK前台亮屏，SCAN_REQUESTED，核对系统GATT确实新增该应用的扫描记录/无失败。两个观察器已就绪才协调一次实体BOOT；30秒窗口只观察精确地址的实际名称和HID服务，Windows分别观察主ADV/scan response，Android合并record。若双方收到目标，且仍处当前授权窗口，才可正常系统扫描配对；超过窗口不自动连接。后续一次正常绑定及独立实体观察/执行是既有合同，不替代安全。未观察不臆测、不得复刷或放宽认证；所有当前窗口关闭后恢复Windows Off，按完整安全流程交还原M6。
