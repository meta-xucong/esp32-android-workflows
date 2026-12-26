# M54-C1 普通UID独立真实拒绝验收（vivo）

用户明确方便并授权专用vivo S6中性实验。此前原ADB端点offline，TCP不可达，未安装或更改配置；用户确认恢复亮屏/Wi-Fi/USB调试后原实体、原端点和设备身份精确核对，Android API29。实际初始screen timeout600000ms（与上轮30秒不同、为本轮开始前既有值），自动旋转1/user rotation0，屏幕Awake/ON；本轮不改任何显示设置，不恢复旧值覆盖用户当前选择。中兴保持在线且未操作；未接芯片、不进ROM、不刷写、不发HID、不打开社交App。

1. 标准依次安装两个准确已签名实验包均返回Success。实际PackageManager读取两包路径，只读回各自实验APK，SHA256逐件完全一致于文档30/33（16,588B与8,396B），versionCode1/min26/target35；不读取其他应用。两包没有同名历史冲突，未修改安全策略或绕过安装许可，签名包仍仅测试用途。
2. 正常启动观察器，shell对其固定URI确实返回一个有效原生样本：sequence1/epoch6，非零nonce、亮屏非安全锁/awake/display_on/unlocked/foreground/visible全1、五计数0、continuity_verified=0。随后正常启动独立普通UID应用，确认准确实验Activity前台和可见 `PF-UID WAITING`；OEM将按钮显示成大写，准确识别 `CHECK ACCESS ONCE`，未盲点或重新触发。使用一次正常UI按钮操作仅触发该独立实验应用的固定读取（并非shell替其执行Provider查询，也不是HID测试）。
3. 手机实际独立应用页面显示 **`PF-UID SECURITY_EXCEPTION`**，按钮enabled=false。此状态仅在已确认普通应用UID、非isolated、无DUMP许可、准确可见Provider且查询真实抛出SecurityException时由APK源码生成。无Cursor内容、无数据读出、无错误Provider/包不可见成因；这是普通UID真实权限拒绝证据。查询前后均有shell正例：拒绝后同一原生nonce sequence2/epoch11，观察器已后台foreground/visible=0、五计数仍零、连续性仍0；说明Provider存在且仍能供原有授权shell读取，普通应用访问拒绝不是空数据或包不可见。未冒用shell作为普通UID结果。
4. 只卸载两个准确实验包均Success，确认包不存在。当前600000ms、自动旋转1/user rotation0仍与本轮开始一致，屏幕仍Awake/ON；原两台ADB设备仍独立在线，无测试App永久残留。中兴与ESP32没有任何实际输入或改动。

三轮审计：正常shell能读、普通UID固定查询真实拒绝；边界证据独立的无连接前置停机、准确包身份、后台失效、OEM按钮大写精准识别、最终卸载状态已核实；主动验证差异权限，用两个独立签名UID及真实运行结果避免假权限，通过不读取Cursor、不扩大查询范围的合规方法实际证实，不将ABI/包不可见/SDK回执当成授权。至此普通UID实际隔离验收通过；C1原生连续性认证、BLE pointer实际送达仍未验证，现有执行入口继续关闭。本轮仅实机权限验收，不触发之前计划的下一BLE节点。
