# 15 M54-B 第一次真实启动缺口与恢复审计

## 实物证据（2026-12-25；未认证可执行路径）

- 原 ESP32-S3 16MiB 全量备份经分段读取、设备端整片摘要核验。正式程序保留、不触碰手机。隔离固件仅更新已确认 active app0 中 224 个扇区，独立读回通过，但身份握手两次未获得有效回执；不执行配对、F8 或其他输入。COM4 后续默认/USB reset 进入 ROM 写超时，机主物理 BOOT/EN 恢复 ROM 后立即还原。
- 回滚 app0 区域一致；独立全片分区定位仅 NVS 一扇区、coredump 四扇区不同。只复原这五处实际差异，完整 16MiB 设备摘要再次与原镜像一致。机主松 BOOT 后 EN 复位，fresh M6 board-info 完成；正式服务保留。原始镜像及堆栈证据私有，不入 Git。
- 崩溃记录的 Xtensa CORE note 第0任务 PC、保存的返回地址，经与失败固件 ELF 的 addr2line、objdump 和 SDK 源码交叉确认：setup → BLEHIDDevice::manufacturer(std::string) → BLECharacteristic::setValue → FreeRTOS::Semaphore::take。Pinned Arduino 2.0.17 BLEHIDDevice.cpp 中无参 manufacturer() 才创建可选特征，而字符串 overload 直接解引用该成员；旧代码没有创建。崩溃记录剩余元数据不完整，不能声称读取所有异常寄存器或精确异常类别，但真实保存栈与源码明确支持该初始化缺口。
- SDK 对照：Arduino-ESP32 2.0.17 本机 libraries/BLE/src/BLEHIDDevice.cpp；ESP-IDF v4.4.7 [Xtensa core dump port](https://github.com/espressif/esp-idf/blob/v4.4.7/components/espcoredump/src/port/xtensa/core_dump_port.c) 中寄存器与 PRSTATUS 布局。调用返回地址在候选 ELF 中逐一复核。没有获得实物 BLE 配对或 Android F8 证据。

## 最小修复与三轮软件复审

1. 正常：省略可选 manufacturer 特征，避免 SDK 未初始化指针；不改变报告描述符、F8 用法、授权窗口或生产调度。启动发固定无身份诊断阶段（serial、BLE、server、HID、service start 返回、ready/不可用），不是输入、认证、配对或交付回执。
2. 边界：SDK init 的布尔标志早于真实控制器初始化，故读取公开 controller/bluedroid 状态，不使用其乐观标志；server/input/advertising 指针空或 watchdog 不可用均不得进入配对或物理授权，info 显示 unavailable。底层 void service-start API 仅报告返回，不能声称 GATT 手机端可用。诊断阶段保留物理按键授权且启动不会自动 advertise 或发送。
3. 主动找漏洞：主机仅跳过严格 schema + 固定 allowlist 的诊断，并将其写 stderr；在动作命令等待中接到启动诊断认定重启，绝不当作动作回执。伪造阶段、额外字段、重复字段、真值布尔或 unavailable 都不能成为授权；失去回执按原 unknown 不重放。测试覆盖生产代码的真实选项调用、初始化顺序、禁止自动广告、诊断 schema 与无授权路径。

本轮仅离线修改、编译、模拟；不再次接触板、手机、真实用户数据或正式程序。下一次实物测试须新授权、原板身份及当前完整备份再核实，候选稳定启动并 fresh info 明确未配对后，依次验证中立页面 F8、释放、失链。任何异常立即停止并通过已验证回滚操作还原。

离线修复验收：M54专项27项全过；PlatformIO S3 bench target构建成功（6.67s、916928 bytes），SHA256 457dad65b91dbea502536293f18fe17a1f231a6ea0d63f2f1e0072091180018d。旧失败构建与私有崩溃记录留存用于复核，未再次刷写。

补充整体验收：Windows requirements-only 全量 1316 项，1314 通过、2 既有环境跳过、0 失败（182.295s）；前端无代码改动，复跑 UX 93/93 与 Sites 4/4。既有生产 Chromium 29 组场景不重复。原 M6 target 重新构建成功，修复前后固件文件 SHA256 同为 F05A1B639A799E3F60DD6BC937ACC2B1C83D930F1C7192717473831AB3BDE471，原固件不受本次修复影响。
