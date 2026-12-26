# M54-C1 专用 vivo 无COM真实复合读时延预检

用户已明确专用手机可随时测试。核对原已授权vivo实体及同一ADB transport、API29，原设置600000ms/旋转1、0、Awake/ON且非安全锁；中兴仍在线未操作。只标准安装一个已真实认证的 `PhoneFlow Neutral Lab`（文档30确切签名APK），系统实际PackageInstaller确认后返回Success。此前普通UID真实拒绝已经通过，未重复安装UID测试包。

- 首次冷启动实际零计数/前台正常，进入新复合只读预检时OEM前台被短暂切走，原生epoch6→8、awake/display=1但foreground/visible=0，计数并未变化。实际预检报 `native lab visibility or zero baseline lost`、安全锁死；无COM、无ROM、无物理动作。未读取其他App或推断其内容，不将显示亮屏错认前台有效。允许只对自己的观察器做一次正常冷启动，产生新的随机nonce并重新建立独立基线。
- 第二次正常冷启动，唯一准确已授权vivo与同已签安装APK真实入口/末尾身份核验成功；原生零基线、前台/亮屏/非安全锁，实际复合读取 `getprop ro.serialno; content query 固定URI; getprop ro.serialno` 12连续样本全过，测得最短 **266.0ms**、最慢 **391.0ms**，全部小于必要时序筛选500ms。证据状态 `observed_finite`，`continuity_verified=false`、`execution_authorized=false`。时延包含真实ADB往返与前后序列号验证，但不含后来真实serial ACK；证明时序必要门和有限读取正常，不等于实际送达或充分证明600ms短期动作窗口，后者必须再次遵循真实剩余时间判定。
- 此轮完全未连接或操作ESP32/串口、未进入ROM、未刷写、未发送HID、不接社交App、未修改手机显示配置、未改正式程序。为了避免下一步重复标准安装，按授权暂保留准确观察器，后续验收结束须卸载并恢复原初设置。如不能进入下阶段即清理此测试包。非预期前台应再次失效，不复用旧nonce或已失效授权。本轮没有通过有限样本假冒真实持续可见性、实际BLE连接或鼠标事件证据。
