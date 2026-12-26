# 02 固件与硬件设计
当前设备的 S3 N16R8 配置及 M6 info 已证实，确切 USB 端口接线、PHY 配置、板上桥接芯片需查板图/实物，不能由 COM4 推断。ESP32-S3 支持 BLE，USB OTG 与 Serial/JTAG 共用内部 PHY；C3 的 USB Serial/JTAG 不是通用 OTG；经典 ESP32 无 S3 原生 OTG。依据 [Espressif USB](https://docs.espressif.com/projects/esp-iot-solution/en/latest/usb/usb_overview/usb_overview.html)、[S3 USB Device](https://docs.espressif.com/projects/esp-idf/en/v5.1.2/esp32s3/api-reference/peripherals/usb_device.html)、[S3 BLE stack](https://docs.espressif.com/projects/esp-idf/en/latest/esp32s3/api-guides/ble/overview.html)、[BLE HID](https://docs.espressif.com/projects/esp-techpedia/en/latest/esp-friends/solution-introduction/esp-ble/esp-ble-solution.html)。
候选首选串口主机链路与标准 BLE HID 外设（经正常 Android 用户配对）。具体标准报告种类从所用官方 SDK 支持的键盘/鼠标/触摸相关描述符选择，不凭空宣布所有 Android 识别；必须实测实际 OS 分类、前台接受及等价动作。USB HID 后备需手机 Host，板 Device，另有独立 PC 通信/供电线路经确认，不共插同端口，不混淆 USB Host 及 USB Device。不开发私有系统注入或规避平台检测。保留旧按钮触发协议但编号隔离，按钮事件不能被解析成执行授权。
**协议契约**：版本 v2；host 请求字段 kind（identify/capabilities/prepare/execute/cancel/status）、protocol、board_id、binding_generation、session_id、command_id、deadline（相对时限，由收到起单调计时）、operation（受枚举约束）、payload（按操作验证，无任意 shell）、授权会话的证明由正常配对和主机控制通道保证；响应包含 protocol、boot_id、board_id、session_id、binding_generation、command_id、state（rejected/accepted/dispatched/released/unknown）、reason、capability_version。首轮实施冻结编码、典型长度、队列上限、最大动作期限并写正反向测试，不允许无限文本或无限动作；未知版本拒绝。敏感内容不记录，板不存业务数据、PIN、聊天或配对明文；配对材料由受支持的 SDK 安全持久化，重置前明确撤销绑定。设备标识与固件版本公开诊断，密钥不公开。
**会话状态**：unbound→paired→ready→active（唯一租约）→releasing→ready。失链/取消/超时/看门狗→releasing→offline/unknown，禁止新输入至重新确认。任一输入结束必须尝试释放键、修饰键和指点状态；发送通道断开时不能证明释放成功，应记 unknown，重连先确认中性状态后新会话，不能重发旧命令。命令实际下发前重复 ID 拒绝；同会话相同 ID 查询旧状态，不重新执行；同 ID 不同参数拒绝。板重启 boot_id 变化，旧会话/排队/动作全部失效，不靠无限持久去重；主机的发送账本跨重启保留且 unknown 不重放。板端防卡死采用有界任务与看门狗；切断主机/蓝牙时释放是尽力而为，手机侧状态必须实测。
**编译/升级**：建立独立固件 target，保留 M6 原构建；锁定 SDK 版本，固件构建、容量、协议兼容测试、断连/复位台架。刷写前用户批准并确认板/分区、原 firmware 可恢复（备份及恢复能力实际验证，禁止修改 eFuse/安全锁设置），保存发布产物版本与兼容矩阵；回滚后主机显示旧板仅触发，不误识为 HID 已就绪。

## v2 契约冻结的先决条件与验收
A阶段固定一套有界、可读的消息格式；候选采用长度受限的 UTF-8 JSON 对象，无动态代码或自由字符串命令。整帧、未知字段、未知版本、重复键、异常类型、超出长度和时限一律在产生输入之前拒绝。操作 payload 对各动作单独定义且不接受任意 shell。最终数值（帧大小、最大等待、允许的按键/动作集合）由 SDK/台架测量确认后冻结，不写无法验证的吞吐承诺；默认单条未决，不接受批量并行输入。状态机设计：
- identify/capabilities 只读，既有 M6 info 兼容；没有完整 v2 能力声明时不得 prepare。
- prepare 仅绑定目标、租约、有效期限和能力版本，不发 HID；execute 必须属于相同会话，先检查版本、当前经认证身份、期限、授权、动作能力。
- cancel 不接受新的 execute，已下发无法撤回时报告 unknown；status 仅查询现有事务，不能补发；board restart 使所有 prepare 失效。超时即作废旧 command_id，禁止在新 session 下重送原业务提交。
- 状态响应不包含按键明细、PIN 或消息正文，只可列已分类动作、计数、时延与失败原因；主机与设备实际观察分别举证。
- 只读 identify 不意味着设备本身可信。连接变化需重新确认原已配对目标，板协议不能直接接受模型或远程未批准连接。
### 延迟／乱序接收契约
接收端 PREPARE 时根据板端单调时钟确定一次性短期截止；EXECUTE 不得在收到时重新开始相对TTL。host 应在自身 deadline 前发送，并按网络时延/时钟误差留出余量；不能把主机时钟直接作为板端时钟。执行帧须匹配原板端准备记录的 boot/session/generation/command_id 与期限，接收时等于或超过截止全部拒绝。迟到取消不能使先前已经超时的 execute 重新生效。无法保证主机 deadline 就不发起准备；现场测量时限后冻结，无同步证明时采用保守短期板端租约。已发出且回执丢失必须记 unknown；不能通过重发执行恢复，释放/重新确认前停止原会话。M54-A 合成接收端仅验证此状态机，不包含任何传输或HID实现。
主机在收到 PREPARE 确认后还须验证保守上界：主机收到确认的单调时刻 + 协商的接收端租约长度 + 经实测的时钟速率误差裕量 < 主机动作 deadline；不成立直接停止，不发送 EXECUTE。准备也可能迟到，因此不能仅在发送 prepare 前检查时限。
