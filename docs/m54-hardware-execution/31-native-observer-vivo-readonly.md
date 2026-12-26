# M54-C1 vivo 原生中性观察器真实只读验收

本轮只在已获用户授权的专用 vivo S6 (Android 10 / API29) 完成临时标准安装和独立中立 Activity 观察。未接 ESP32、未刷写或发HID、未启动社交软件、未操作中兴和正式工作台。该结果不构成 C1 指针接收或连续 provenance 认证，不升级 `continuity_verified=0`。

## 实际证据

- 先前两次普通安装受OEM系统确认中止（`INSTALL_FAILED_ABORTED: User rejected permissions`），第二次明确观测系统 PackageInstaller 前台；没有打开未知权限或绕过。用户本轮明确方便确认后一次标准安装返回 `Success`。原已知vivo硬件身份与无线ADB端点准确核实，安装前同包不存在。实际安装的独立包仅从该包路径读回到临时目录，16,588B SHA256与文档30的离线签名包完全一致；PackageManager实际versionCode1/minSdk26/targetSdk35、versionName 0.1-neutral-offline。安装未触及其他软件。
- Activity未启动时 Provider 返回 `No result found.`。首次标准启动产生真实非零32位十六进制nonce、sequence1、epoch6、回调注册1、`awake/display_on/unlocked/foreground/visible=1`、`secure=0`、五计数0、`zero=1`。几十秒后第一次实际焦点丢失正确观察为foreground/visible 0且epoch6→8→9；无证据说明焦点为何丢失，不读取或推断其他软件。再次启动旧存在实例没有可靠恢复前台；仅停止自己的实验包并正常冷启生成新nonce使基线重新有效。不能为方便把后台窗口误判为可用。
- 新冷启动：12次连续只读查询，同nonce、sequence每次+1、设备单调时间严格增长、epoch维持6、持续各次采样零计数/亮屏前台。宿主实测281–437ms，中位360ms（包含adb命令与设备往返，不等于系统事件实时延迟）。短序列没有超过现有1s fresh门，但不是连续证明；当前600ms prepare期限也不能凭此假定任何多次查询组合一定够用。
- 正常按HOME（仅系统导航）：同nonce epoch6→8，foreground/visible=0；重新打开该Activity同nonce epoch8→10，foreground/visible=1。KEYCODE_SLEEP（仅正常系统电源）后 epoch10→16，awake/display_on/unlocked/foreground/visible全0；普通KEYCODE_WAKEUP及非安全锁dismiss后 epoch16→25，五状态1。所有观测仍保留continuity_verified 0；没有通过ADB注入本地页面的键鼠输入制造正向计数。
- 实际旋转：原自动旋转1、user_rotation0。临时正常Android旋转设置切到90°，系统配置确认ROTATION_90，原页面nonce失效，新的Activity sequence1/epoch6；恢复原设置后再次新nonce。已核实原自动旋转1/user_rotation0。旧nonce不得被重用为继续执行的证明。
- 7个仅指向该实验Provider的负例均真实拒绝：错误URI路径、query参数、projection、insert、update、delete、call。真实shell只读查询成功，普通非shell调用者拒绝仍仅静态验证（本轮未安装额外客户端）；不把shell权限冒充其他UID。正常结束force-stop准确包后Provider返回No result found，`adb uninstall`成功、pm path确认包不存在。最终确认原屏灭30秒、自动旋转1/user_rotation0及屏幕Asleep/OFF恢复；vivo和中兴仍为各自独立ADB在线记录，只对vivo执行了设备端命令。

## 三轮核实

正常：安装身份、基线、只读真实查询、单调计数、恢复和卸载证据均满足本轮协议。边界：焦点丢失/重入、系统熄屏及锁屏、恢复、真实旋转重建、Activity不在时的空结果均观察到失效；未把可恢复当作旧授权恢复。主动找漏洞：非法URI、参数、投影及四类写调用拒绝；安装安全窗口不绕过，实包hash校验，临时状态恢复，无其他应用/客户信息。禁止假定普通非shell真实测试已通过，禁止把12个点采样标为整个区间连续可见。APK自身仍不接执行门，未证明鼠标事件归属或BLE delivery。

## 下一步软件门

先以这里真实数据建立独立 native lab target、同一实体/签名+nonce绑定、严格解析、fail-closed hosts、时序预算及仅可撤销的证据传递测试；继续保留prototype的非认证标记。真实观察器采样存在OEM焦点变动，且单样本中位360ms；600ms准备窗口不能插入两个或三个无上界的ADB查询，需先设计并验证可靠事件边界与真实连续来源，而不是直接拉长硬件授权时间。完成软件审计及独立真实连续性证明、实际物理来源的接收证据后才另行授权新的C1中立测试。此前不启用C1执行入口。
