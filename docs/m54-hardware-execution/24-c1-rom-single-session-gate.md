# 24 C1 第二次预检与单串口 ROM 校验建议

本轮未改任何闪存。机主复位后，原M6握手、容量/映射及正式工作台均正常。候选和原备份hash、精确范围与ROM物理身份、容量及五项安全信息均一致。第二轮第一条ROM-only命令成功，返回留置ROM；约2.7秒后第二条安全状态读取成功，也返回留置ROM；紧接第三条完整16MiB ROM-only verify在ROM同步时持续无串口响应，尚未读取任何闪存摘要。随后原M6 fresh info成功，说明留置ROM跨CLI重新打开串口并非可靠。不能据此推断完整ROM摘要命令本身失败，不能确定USB线、Windows USB Serial/JTAG、自动复位脚或设备ROM具体根因。原版正常，不额外复位、不试刷。

## 已有证据及结论

- 原16MiB的stub device digest已真实通过多次；ROM-only对原精确921600字节app0范围也已真实通过三次。不能把其中任何一项代替本次候选独立ROM-only读回。
- SDK4.5.1的verify_flash直接调用ESP32 ROM可用SPI_FLASH_MD5，指定0x0及完整16MiB文件会按实际文件长度核对；默认校验操作不会写flash，调用之前可能正常重置以进入ROM。完整ROM-only命令目前**未实际走到MD5**，所以不能承诺这个方案一定可靠。跨CLI no_reset(关闭端口再打开)更不能继续被当作可靠前提。
- Espressif [esptool v4 Python嵌入](https://docs.espressif.com/projects/esptool/en/release-v4/esp32s3/esptool/scripting.html)支持在Python中调用esptool；本机4.5.1的main(argv, esp)支持此前已打开的loader，且只有非external_esp时在结束关闭port。ESP32-S3相关代码明确USB-JTAG-Serial有专用复位序列，使用Windows DTR/RTS控制；不同reset行为可能导致重新打开端口时发生状态变化。这是应调查的方向而非已证因果。

## 推荐最少后续动作（本轮不执行）

1. 优先一次正常SDK连接到明确的原板ROM，并保留同一个已打开的串口对象，在一个只读流程内核验当前MAC、容量、安全字段，直接使用同一ESP32-S3 ROM的flash_spi_attach及SPI_FLASH_MD5核对完整原16MiB，并核对225扇区精确原范围。此方法与官方v4嵌入及本机源码一致，避免stub上传和多次关闭/重开端口。不得用自制串口协议或修改SDK。只读验证后正常恢复M6并fresh info；任何错误立即停止。
2. 如没有合适嵌入工具，单条指定芯片/串口/115200/no-stub/default_reset的官方verify_flash对原16MiB文件是次选，此操作也仍需首次实证，不能承诺可靠。已验证物理身份后才可用，不猜端口。只有设备侧完整及精确摘要实际成功，才能讨论候选最小写入。
3. 若连接仍不稳定，最少机主动作一次正常BOOT+EN进入下载并松开BOOT，确保无其他串口监听程序，直接插稳定数据线。一次验证完成后按正常EN恢复M6。若同样失败，换已知良好USB数据线、直连端口或受支持标准USB-UART接口以区分原生USB/驱动/供电问题，先确认实际硬件与接口能力，不盲目修改板端电气/安全设置。
4. 后续实际候选写入仍必须严格遵守独立ROM-only读回、精确原备份及失败回滚。若使用同串口SDK完成写后重新计算摘要，只能经另行授权且先证明此模式在原版上的实际可靠性；不可当作目前已过。若需求坚持独立重新建立连接的验证，则必须该独立连接实际成功才启动候选。成功后人工一次EN，才允许开始新一轮正常配对与中立运行观察。

本轮没有其他硬件或手机动作、未推仓，留在正常M6。
