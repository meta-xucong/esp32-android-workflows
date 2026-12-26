# 18 M54-B 第四轮真实中立 F8 端到端验收

## 实际结论

2026-12-25 北京时间21:42:15，机主明确确认手机前台中性页面恰好显示 **按下1次、释放1次**。固定标准 F8 的正常蓝牙键盘路径，含独立真实实体按放、单次请求、手机事件和释放，首次完整端到端通过。此项为单次固定键真实验收，不证明指点、触屏、长按、滑动、键盘任意文本/Unicode、锁屏或社交平台写入，不标记生产 hardware-ready。

## 实际证据（候选 4cc14815e085e9038d70e050c6e625ca4ec4062b）

- 刷前 fresh M6、物理板身份及安全字段一致，真实16MiB完整备份设备侧摘要匹配。仅替换活动 app0 的225扇区（0x10000–0xf0fff）；精确原范围独立读回、候选写入及独立校验均通过。三次 fresh info 同物理板/boot、unpaired idle；新增真实 diag 正常，raw/stable/IRQ计数均0。
- 正常蓝牙配对后21:38:40用户确认配对，fresh info paired=true/idle。第一次物理按放仅用于蓝牙开放，诊断形成 edges=2、raw press/release 各1、stable press/release 各1。
- 只读观察窗口 board-side begin observe 真正接受 released state，初始计数保持上述基线，attempt waiting/attempt_ready，板uptime 304793ms；用户在提示后按住约0.3秒并松开一次，终态 edges=4、raw press/release 各2、stable press/release 各2，attempt complete、reason armed、gate rejected，uptime 332859ms，grant_observed=true。此次仅观测，5秒授权自然过期，观察模式固件及宿主禁止发送。
- 中性单页实际 HTTP200 且初始按下0/释放0，CSP禁止网络提交，根路径不提供工作目录。21:40:45机主确认手机该页前台；fresh diagnostic 同实际 board/boot/已过期观察session，observe complete。独立 begin execute 由板明确确认稳定释放并生成新 waiting attempt；宿主提示后，用户单次实体按放。这次宿主收到过已知晚到 info 帧，按关联协议忽略；没有重复执行或发送。
- 宿主执行尝试返回 exit=0/status=unknown/certified=false；板端独立 diag 同原 board/boot、观察相比 fresh session、paired=true、execute attempt complete、reason armed、gate unknown；edges=6、raw press/release 各3、stable press/release 各3、info_q=6、diag_q=295。本轮执行恰好增加2个原始边沿、稳定按放各1。硬件回执 unknown 不声称 HID 已送达，仍按不重放处理。**实际送达依据机主21:41「有了，这回对了」及21:42:15精确确认按下/释放各1次**，中性页面没有视频、音轨、聊天或外部平台交互。
- 一次固定F8下发和中性释放，就此停止，不使用真实应用。暂未做长期、掉线、重复周期、第二台设备或其他输入类别的实机认证。

## 安全恢复

临时单页服务关闭，原物理板与安全字段再次核对；由原完整备份恢复225扇区。独立分区核对确认除NVS之外全片一致（包括coredump，无新崩溃记录），NVS仅0x9000、0xa000两处实际变化扇区被还原。最终 esptool 验证原16MiB全片 digest matched、退出ROM并正常启动，fresh M6 board-info completed/mapped=true/16MB/GPIO0，原正式8765进程不变。测试bond板端无残留，机主可在手机正常设置忘记本次测试外设。所有原始备份、真实日志、板身份只保留本地私有，不入仓库。

## 下一阶段边界

第四轮真实验收只完成 M54-B 的固定 F8 最小能力、连接、授权及恢复关口。后续需按文档04与09逐个验证合法Android输入类别及能力：用户另行明确授权后先在中性目标验证实际功能、物理目标确认、输入/释放、断连及人工优先，再扩展适配。ADB观察默认、显式兼容模式以及 production hardware-ready 认证门维持现状。本次候选未部署、未推送Git，实际板恢复旧M6；没有将单次固定F8证据泛化为可完整手机控制。
