# M54-C1 独立中性观察器 APK 离线签名与实机只读门

范围：在原 `M6` 固件和正式工作台都不变的前提下，建立独立Android测试包的可复现离线构建流程。**未安装、未接手机或ROM、没有任何HID执行、没有社交平台功能，也不改变真实执行guard。**

## 软件证据

- 官方 SDK repository `https://dl.google.com/android/repository/repository2-3.xml` 中 `build-tools;35.0.0` Windows记录：`build-tools_r35_windows.zip` 大小59,878,107；SHA1 `af059bb67cf7786f45ee0db85e2d24985df1b4b6`。通过官方 HTTPS 下载后逐项核实一致，仅解压隔离工作树的 `.local/neutral-apk-tools`。未改全局SDK/JDK或环境；签名流程使用官方 [apksigner](https://developer.android.com/tools/apksigner) 与 [zipalign](https://developer.android.com/tools/zipalign)、aapt2，编译依赖已有SDK35/JDK17/R8。官方元数据SHA1用于核对下载大小与校验值，不将SHA1视为额外独立认证来源。
- [package_offline.py](../../android/bench-neutral/package_offline.py) 不调用ADB、ROM、网络或设备命令。每次独立本地构建：源清单精确匹配→Java与epoch单测→D8 API26→aapt2 link→DEX装入→zipalign→自签→apksigner验签→实际二进制清单/permissions/badging/ZIP检查→原实签DEX篡改拒绝→只在全通过后保存APK与证据。实际签名采用一次性RSA2048 PKCS12，随机口令仅子进程环境变量；scratch目录正常流程清理且不上传、不提交，无法用于后续更新或生产。每次新签名证书不同，本次文件与证书指纹同时构成之后安装前的核对对象。
- 此次真实离线打包 APK 16,588 bytes；SHA256 `3f78258e37b3b439283a8fcd5aa47f30877227c31250367442014c8bd0f0f581`，证书 SHA256 `1a992c5fc8cc8b070e4f9695a076f15ed0eea44be19000b3edab9390c4277328`。apksigner从API26验签、v2/v3 true，恰好1签名者；实际DEX单字节损坏验签拒绝。zipalign -c 4 通过；包名 `org.phoneflow.benchneutral`，min26/target35，不可调试；`aapt2 dump permissions` 无uses-permission，实际manifest只有普通启动Activity和 `DUMP` 双读写权限、禁止URI授权的固定Provider；无Internet、无辅助功能、无设备管理/外部存储、无跨应用读取/输入权限。ZIP只有二进制AndroidManifest、classes.dex、resources.arsc，无额外素材、脚本或个人数据。
- 6项新增专项（权限漂移、额外组件、根清单sharedUserId、backup/cleartext/provider/SDK权限变化、额外载荷和调试、严格正例）通过；累计M54专项113项全过。未涉及正式持续运行逻辑，复用上一轮Windows1395全量与UX101、固件构建证据；本轮不宣称重新跑全量。APK为独立本地实验文件，不进入公开源码包。

## 三轮独立审计

1. 正常：真实官方工具产生标准Android APK，签名方案覆盖vivo Android10/API29（兼容范围由工具验证，不等同已安装）；证书与文件完整性凭证、源码最小权限、APK实际内容一致，构建失败不导出正式文件。
2. 边界：无权限/SDK缺失、错误包名、错误版本、额外部件、可调试、篡改/压缩错、证书不匹配或已安装同名包均不自动替换。重复构建使用新证书，不伪称可直接升级；用户确认卸载仅实验包后才允许换版本。有效签名不代表系统一定允许ADB shell读Provider或OEM回调完整。
3. 主动找漏洞：清单增加网络/导出服务、URI grant/backup切换、ZIP附加资产、DEX篡改均阻断。Provider既要求Android系统DUMP，又在代码中逐请求要求shell UID2000/精确只读URI；查询不提供其他屏幕、账号、输入详情，不把网页nonce代替native nonce。用户界面只保证观察自己的Activity，永远返回 `continuity_verified=0`，签名不是物理BLE来源证明，更不是执行授权。无设备安装、无触发、无执行，实际控制流仍fail closed。

## 下一阶段：最小 vivo 中性只读验收（必须另外获得真实安装与手机操作授权）

1. 仅对已授权的vivo S6核对已存在ADB物理身份及用户选择；中兴不操作、共享ADB服务器不重启。安装前核实本地APK SHA256与证书指纹、无已安装冲突包。使用标准Android安装流程仅安装此独立包；如系统拒绝或要求确认，由用户正常确认，不能改安全策略，不安装第三方工具。记录实际安装包证书/身份并确保匹配；不保留任何用户内容。
2. 通过正常启动Activity，让页面自身保持亮屏并展示独立 `PF-NATIVE` nonce和全零计数。同一明确设备的shell只查询固定 `content://org.phoneflow.benchneutral.state/state`，验证schema、真实前台/非安全锁、原生时间/顺序和零计数。仅在中立页面做有限测试：故意切前台/熄屏或锁定、回到页面、旋转/重建；查询变化与失效状态，测量单次和连续采样延迟。不得通过输入注入制造正向计数，不接BLE、不要求物理按钮，不启动指针执行。
3. 对错误URI/写入请求/非法调用做只在实验Provider范围内的拒绝验证；普通非shell应用拒绝只能用合规、独立且额外授权的测试客户端或明确标记未验，不能靠shell权限模拟非shell成功。退出/卸载实验包，恢复显示设置和设备状态。无任何社交app读取。
4. 实机回调和查询验证过后，仍需要独立 native目标+可信回执来源的设计和实现、身份绑定、连续性及物理来源证据；不得把 `continuity_verified=0` 改成 true 或启用C1执行门。仅当另一次独立认证真实成立并经审计，才另行授权测试固件和单次中性移动。
