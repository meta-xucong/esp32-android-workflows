# M54-C1 API29 标准显式配对（同一实验扫描器）

## 依据和不变项
- 实际已在同一候选三号物理窗口收到：vivo 地址过滤标准 BLE Scanner 18 records（名称/HID/legacy/connectable 各18）；Windows 318 records（主ADV/HID213、扫描响应/准确名105、错误名0）。实际SDK启动/停止各3，终态不广播，连接、认证、HID动作全0。确认射频、标准服务及名称接收，不再重复RF测试。
- vivo系统蓝牙设置即使此后返回仍不列实验设备；这是标准Settings发现路径的缺口，未证明平台本身不支持BLE。改用正规公开 Android [BluetoothDevice.createBond()](https://developer.android.com/reference/android/bluetooth/BluetoothDevice#createBond())（API19，Android10普通BLUETOOTH_ADMIN），异步请求由系统服务处理用户交互。绝不使用 Android10 的隐藏 transport 重载、PIN、私有反射、自动接受弹窗、取消/清除配对或改安全参数。
- 保留同一scanner包名，仅需要一次更新安装；现有实验APK使用独立一次性签名证书，因此不能直接覆盖，须明确只卸载该测试scanner后安装新版（原中性观察器保留）。固件不变、不再刷、不操作手机、不更改真实系统选项。

## 具体行为
扫描器原有地址过滤、API29及最小权限不变。只有新鲜（结果系统单调时间距当前不超过2秒且非未来）、确切编译绑定地址+完整实验名称+HID UUID+可连接的同一原生复合记录，才短暂启用实体界面按钮“配对本实验设备”。页面失焦/暂停/超时停止；按钮被点击还需确实前台、有焦点、当前新鲜且未消费。点击消费一次、先停止扫描成功、读 public bond state 必须 NONE，然后仅调用一次无参数 createBond。若失败/已有或处理中配对/超时，均不再尝试；45秒终止观察并标结果未知，不以私有API撤销或反复调用。固件自身物理BOOT开放30秒仍是实际认证门；手机新鲜广播与用户显式按钮不替代该门。

监听正常系统 ACTION_BOND_STATE_CHANGED 仅用于唤醒准确目标的公共 getBondState 查询，不相信广播附带状态，不处理任何不匹配地址、不存密钥/地址。BONDED_SYSTEM 只表示Android报告已绑定，不等于真实HID连接/加密认证。仍须独立核实同板boot、真实 BLE connect/加密/auth_ok 和设备状态，才进入此前独立中性观察、执行测试；不自动连接其他设备、不发输入。

## 三轮审计与证据
1. 正常：Java两项专项验证精确地址计数和PairGate身份、名称、HID、可连接、用户消费；Python3项及6 manifest负例通过。实际APK官方aapt2/d8/apksigner/zipalign构建，v2/v3一签名者、DEX篡改拒绝、最小二进制权限和仅APK三文件。
2. 边界：未来/迟到/过期、失焦/重建、同名不同地址、服务或连接属性缺失、未用户操作、旧/处理中绑定、扫描停止失败、系统拒绝及异步超时均不自动发起或重试。系统UI正常处理必要用户交互；收不到认证回执不假装成功。
3. 找漏洞：新 check_pair_dex.py 实际最终签名DEX在包仍临时私有时强制离线门，证明唯一 public no-arg createBond 在 requestPair 中，先检查焦点、消费、停止扫描及公共bond state，真实 onCreate 安装 listener、synthetic onClick 确实调用该入口；public getBondState读回链存在，禁止隐藏/私有/直接连接方法。旧只读APK真实被该门拒绝；RAW反汇编含私有目标地址绝不输出/保存。仍须真实系统配对和固件认证实证，不能以DEX替代实机。结果APK16588字节，签名/哈希仅本机验证文件。

## 最小下一轮
仅替换准确vivo上的同名Scanner实验包（标准安装、用户定位弹窗正常授权）；原中性观察器已安，不重复安装。新scanner前台显示零计数，官方 BLE扫描 registered 启动，板端同boot safe idle。此时只需一次新BOOT物理窗口；准确广播到达后用户点击已启用的“配对本实验设备”，系统若提示则用户正常确认（不自动隐藏/确认、PIN要求则停止）。同一30秒窗口尽快核实板端 auth_ok 及真实系统绑定，失败不重试、不复刷。成功后正常前台中性观察器、两次独立物理操作分别观察/执行，单一固定无按钮相对指针，禁止重放。完成后精确恢复原M6和仅实验软件/设置；正式工作台不动。
