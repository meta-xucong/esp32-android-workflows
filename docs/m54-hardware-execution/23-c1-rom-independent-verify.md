# 23 C1 ROM/stub 传输阶段复盘与独立校验流程

## 已证与未证

上一轮候选写入工具自身MD5成功，随后默认自动重启，约1.6秒后发起新独立verify。该次ROM握手成功，芯片与MAC已识别；在输出“Uploading stub...”后即因RAM写入超时终止。没有“Stub running”、没有切换到460800、没有执行独立verify命令。先前及后续使用同一板与同一串口的多次stub传输成功，原完整闪存恢复后校验成功。因此能够定位到ROM至RAM stub装载阶段，不能进一步断言物理USB线/芯片损坏、串口时序、设备重枚举还是ROM暂态；不是已经观察到C1候选启动异常或镜像读回不一致。

## 官方支持的替代路径

- Espressif [esptool v4 高级选项](https://docs.espressif.com/projects/esptool/en/release-v4/esp32s3/esptool/advanced-options.html)：no-stub使用ROM loader；no_reset避免额外复位，no_reset_stub保留stub，hard_reset可能无法从某些USB下载模式退出。
- Espressif [esptool v4 高级命令](https://docs.espressif.com/projects/esptool/en/release-v4/esp32s3/esptool/advanced-commands.html)：write_flash自带MD5验证，verify_flash可再次针对本地文件独立验证。
- Espressif [串行协议](https://docs.espressif.com/projects/esptool/en/latest/esp32s3/advanced-topics/serial-protocol.html)：SPI_FLASH_MD5 ROM和stub均有返回格式定义。
- 当前宿主实际使用esptool 4.5.1：__init__.py先执行run_stub，之后才change_baud；loader.py run_stub检测已在运行的stub并可跳过重新装载；flash_md5sum直接调用ROM/ESP32可用MD5命令；cmds.py verify_flash比较设备此次计算的摘要与本地文件摘要。源代码支持no_reset和no_reset_stub语义，本次不以文档推断真实结果。

## 仅只读验证的实际结果

已经恢复M6且全片通过后，单独ROM-only/no-stub/115200对原app0起始225扇区独立verify成功，不需要上传RAM stub。随后保持板端ROM模式、不额外复位（先after no_reset，后before no_reset），再次执行两次相同区域verify均成功。测试完全没有写闪存、没有涉及手机；但最后自动hard_reset未能退出当前ROM状态，一次有界只读flash_id并执行SDK默认hard_reset仍未恢复M6应用握手。原数据已验证，无需重写；需要机主松开BOOT后按正常EN/RESET或USB拔插恢复。不能承诺全程无需物理动作。

## 下一次试验的可复用顺序（尚未执行）

1. 确认同物理板、backup hash、实际活动app0、独立设备侧全片原摘要。准备只包含225个目标扇区的候选及原始镜像，永不执行全片擦除、bootloader/partition写或安全字段更改。
2. 经明确机主授权，仍只用已证明的SDK正常app0写入；写前暂停对应板端工作，进入下载后保持ROM，指定after no_reset，不在写入后立即启动候选。stub写完的soft reset留置ROM过渡尚未实机证明，作为独立校验明确前置；如果SDK返回异常或设备不在正确ROM中，即停止，按回滚校验，不按已写成功直接放行。
3. 同一COM、身份未变，独立新调用使用115200、no-stub、before no_reset、after no_reset，verify_flash精确候选范围。禁止仅凭写入自带MD5认定已完成独立校验。任何不一致、无证回执、超时均不启动候选、不进行用户配对、不重放；只允许完全不写的重新建立连接或按回滚路径，绝不继续尝试输入。
4. 校验成功后机主如果需要，只按一次EN/RESET（不按BOOT），确认fresh稳定候选info，保持未配对及idle。随后才可以安排正常配对、独立物理按钮观察，再由第二次实体授权进行固定无按钮指针动作；每次按放都独立，旧观察不可用于发送，不重放。
5. 停止后恢复原app0精确区间，仅补实际差异扇区，独立全片verify，按正常EN恢复原M6并确认fresh board-info；先前两种回滚路径均不能代替此检查。

三轮确认：正常路径减少候选提前启动和stub重复上传；边界路径区分ROM连接、stub装载、校验、应用启动的四种独立失败，不把自动RTS提示当M6已运行；主动找漏洞，读回无证始终失败、原备份及物理身份固定、旧成功证据不替代当前校验、不连真实平台。
