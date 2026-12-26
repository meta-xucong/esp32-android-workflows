# M54 实施文档总目录
基线：M53 05871144；M54 初版设计 10bac35。此目录含实施规范及逐阶段真实证据；各阶段独立记录已实现/待验，不能据实验室证据启用生产硬件入口。若与旧说明冲突，以本目录当前决策为准，M53 已验收业务保持。
|文档|内容|
|---|---|
|[00](00-scope.md)|范围|
|[01](01-callgraph.md)|调用链|
|[02](02-firmware.md)|固件|
|[03](03-host-port.md)|主机|
|[04](04-android.md)|安卓|
|[05](05-binding-scheduling.md)|设备绑定|
|[06](06-business.md)|业务迁移|
|[07](07-console.md)|交互|
|[08](08-release.md)|发布|
|[09](09-delivery.md)|实施分解|
|[10](10-test-matrix.md)|测试矩阵|
|[11](11-design-audit.md)|设计审计|
入口和范围：先读 00、01、09；固件 02、Android 04、PC 03 必须共同确认能力契约；真实设备未经用户安排不得操作。

[12 M54-A 软件实现与三轮审计](12-stage-a-audit.md)

[13 M54-B 固件台架与 C/D 软件边界](13-stage-b-bench.md)

[14 M54-B/C-D 软件集中审计](14-stage-b-audit.md)

[15 M54-B 真实启动缺口、原固件恢复及离线修复](15-stage-b-boot-repair.md)

[16 M54-B 二次真实台架与串口边界修复](16-stage-b-serial-boundary.md)

[17 M54-B 第三轮现场证据与按钮观察先行](17-stage-b-button-observation.md)

[18 M54-B 第四轮真实固定F8端到端验收](18-stage-b-real-f8-acceptance.md)

[19 M54-C1 中立相对指针与分能力认证矩阵](19-stage-c1-pointer.md)

[20 M54-C2–C6 离线观察合同、配置呈现与实机门](20-stage-c-offline-observation.md)

[21 双实体无线连接与控制台配置隔离专项](21-dual-device-observation.md)

[22 C1 首次启动前校验输运异常与原固件恢复](22-c1-transport-preflight.md)

[23 C1 ROM/stub 输运诊断与独立读回流程](23-c1-rom-independent-verify.md)

[24 C1 第二次预检与单串口 ROM 校验建议](24-c1-rom-single-session-gate.md)

[25 C1 单串口 ROM-only 实际无写验收](25-c1-single-session-read-only.md)

[26 C1 ROM 分块读回离线实现及核验合同](26-c1-rom-blocked-digest-contract.md)

[27 C1 原片 ROM 分块真实无写通过](27-c1-rom-block-real-read-only.md)

[28 C1 vivo 实机中立指针记录及回滚](28-c1-vivo-neutral-acceptance.md)

[29 C1 可见性、单串口与匿名诊断](29-c1-neutral-gates-and-diagnostics.md)

[30 C1 独立中性观察器 APK 离线签名与只读实机门](30-native-observer-apk-gate.md)

[31 C1 vivo 原生中性观察器真实只读验收](31-native-observer-vivo-readonly.md)

[32 C1 Native 有限证据接入及控制器离线回放](32-native-observer-finite-replay.md)

[33 C1 普通UID权限与BLE中立送达最小下一轮](33-c1-uid-and-ble-minimal-next.md)

[34 C1 vivo 普通UID独立真实拒绝验收](34-vivo-ordinary-uid-real-denial.md)

[35 C1 专用vivo原生有限观测单次中性台架入口](35-native-vivo-single-lab-entry.md)

[36 C1 vivo无COM真实复合时延预检](36-native-vivo-real-time-preflight.md)

[37 C1 新诊断候选安全写回及配对物理窗口未触发](37-native-vivo-pair-window-timeout.md)

[38 C1 BLE广告最小修复及集中台架流程](38-c1-ble-advertising-minimal-repair.md)

[39 C1 广告真实setup接线与最终ELF调用链验收](39-adv-setup-link-regression-gate.md)

[40 C1 Windows/vivo独立无线与Android10定向扫描](40-independent-rf-and-android10-scan.md)

[41 C1 Android10公开标准显式配对](41-android10-public-bond-lab.md)

[42 C1 原生持久读取时延优化](42-native-persistent-read-timing.md)

[43 C1 实际正向鼠标移动及独立未知事件分类](43-pointer-real-receipt-categories.md)

[44 C2–C6 离线开发收敛与实际执行门](44-stage-c-offline-completion-gates.md)

[45 C2/C3 原生固定中立靶只读手势诊断](45-native-neutral-gestures.md)

[46 C4–C6 独立原生观察证据合同、公开API限制](46-c4-c6-native-observation-contract.md)
