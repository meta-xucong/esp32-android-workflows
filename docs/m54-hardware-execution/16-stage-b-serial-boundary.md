# 16 M54-B 第二次实物台架：已连接，未执行；串口边界修复

## 事实及恢复证据

- 第二次修正固件真实启动，连续三次 fresh info 同原板及 boot、未配对 idle；用户正常蓝牙设置配对，连续两次 paired=true、同 boot、idle。用户手机同 WLAN，打开只读中立页。实体 BOOT 物理授权后，宿主等待状态时 JSONDecodeError（首字符无效）；异常栈在 bench_probe.py 轮询，尚未进入 probe、prepare 或 execute。后续同板同 boot paired=true、session 非零、rejected，符合 5 秒授权超时。用户确认页面没有 F8 按下/释放显示。因此仅证明 BLE 正常连接，未认证任何输入。
- 原工具未记录可疑帧原始字节，无从证明它究竟为空行、USB CDC 杂讯、残帧或其他；不以猜测替代真实证据。依据旧源码明确发现三项风险：每次交换重置局部缓冲导致跨超时的半帧消失；固件 arm 时异步发 info，而 host 主动轮询也发 info，无法关联并可能消费过时状态；只读噪声直接终止授权等待。
- 临时 HTTP 服务关闭。精确 app0 224 扇区及仅 0x9000/0xa000 两个实际变化 NVS 扇区恢复，其他分区含 coredump 均原样；16MiB 独立设备摘要完整一致，正常启动 M6 fresh info 完成。手机端由机主在正常设置中可清理测试配对。原串口、正式8765保持。所有真实记录仅本机私有，不入Git。

## 软件修复及三轮审计

1. 正常：info 请求为 v2 info 加 8位非零十六进制 query nonce，板只回显对应 query；删除 arm 主动 info，消除异步同型消息。宿主只接受当前相关响应，旧的已知 query 响应可忽略（绝不成为当前授权）；实际准备前再次读 info 且锁定首次捕获的 board、boot、session、generation。等待实体按键前先通过 fresh idle/paired，明确提示操作者，不接受旧 armed 状态。
2. 边界：串口 reader 跨调用保留未完行；超长行丢到下一换行，不能截取伪造尾部。只读查询内最多9帧、每次1秒、每次探测最多512个不重复 nonce；已知诊断、无效读帧和晚到已知 query 可等待同一请求当前回执，无明文原始帧输出。固件 arm 5秒/prepare最大1.5秒不延长，无新的自动配对或重复物理授权。
3. 主动找漏洞：未知 query、合法动作回执混入读取、非法字段拒绝；动作等待遇到启动、无效或未知回执立即失败/unknown，不重试执行。动作回执仍要求原 command、板、boot、session、代际；query nonce 仅关联读取，非替代物理授权或密码学凭证。手机端中立测试页初始直接显示按下0/释放0，固定F8计数机制不变。

## 离线证据

- C++ 真固件 BenchGate/BenchWire 主机编译并断言通过；专项 34/34（新增真实故障形态模拟：空/乱码、跨超时半帧、晚到 query、超长帧、未知 query、动作串扰、boot诊断、换session）。
- ESP32 S3 bench 与原 M6 target 重新构建成功；原M6候选二进制 SHA 与前轮完全一致。前端UX 93/93（包含初始0计数）、Sites 4/4；无生产前端变更。
- 本轮只做离线代码与虚拟串口模拟。新修复尚未实机验证，不将已连接、模拟、主机回执或编译当成F8真实送达/释放。下次取得新授权后明确 fresh idle、host 已显示物理按键提示，机主一次 BOOT 后只允许单次固定 F8。不启动社交场景。

Windows requirements-only 全量1323项：1321通过、2既有环境跳过、0失败（243.892s）。新bench固件 SHA256 1BE1D1706BF2545CA3F1EF9EC05E6D0243F5D130B132F46061D09C79FFC64A1B。原M6 SHA256 F05A1B639A799E3F60DD6BC937ACC2B1C83D930F1C7192717473831AB3BDE471 未变。
