# M53｜干净 CI 与真实原生 OCR 独立验收

M52 公开主分支 b1e14f9 已发布、单机轮转已完成实测；但 GitHub Actions 51712576090 的无WinRT Windows/Ubuntu 后端失败，且前端动效恢复在无人前台环境超时。本轮不推远端。

**复现**：新建 Windows Python3.12 venv，只安装 requirements.txt，确认 `find_spec('winrt') is None`。原两个测试模块39项出现20个 patch-target 导入错误及一个派生 `reference` KeyError。不是实际安卓/OCR算法错误；测试模块无法导入可选原生组件导致模拟回执未创建。

**修复**：WinRT imports 下沉至真实 `locations`、`pixels`、`recovery_jpeg`、`region_jpeg` 原生动作；接口可被离线夹具替代，缺依赖时真实调用仍抛出 ImportError，不产生文本、像素或假回执。reference/known/novel 三种独立夹具必须各自产生证据才比较结果和调用成本；不忽略缺失或改期望值。修复后原39项全通过；新增缺依赖fail-closed测试通过；含WinRT本机独立用合成无内容PNG验证四个原生函数（真实OCR空结果正确、像素和JPEG格式）。

**前端**：明确CDP模拟普通与减少动效偏好、按真实 document.hidden 判断基线；单独注入可见性变更来验证真实监听器，按暂停/恢复用户存储偏好读回；恢复真实属性。不延迟等待、不屏蔽生产逻辑、不强制隐藏页动效开启。生产构建Chromium28场景及50次夹具写入，全部通过。

**三轮审核**：正常：四个真实原生函数仍可调用、离线夹具同一公共接口；边界：没装WinRT不虚构能力，隐藏/减少动效时保持静态，用户恢复偏好仍保留；逆向：缺失native模块不能假造读屏回执，已暂停或隐藏页面不会因模型/CI设置强制播放，reference样本缺失仍明确失败。

**最终干净全量证据**：Windows 全新requirements-only Python3.12 venv（无WinRT）1281项，1279通过、2既有环境跳过，0失败（219.803秒）；Ubuntu WSL Python3.12.3 使用净化 git archive 独立 requirements-only venv，1281项，1278通过、3环境跳过，0失败（180.883秒，其中多一项为本机未装可选JDK17）。这证明两种本机干净系统的后端可用；不能宣称尚未重新推送的真实GitHub Actions已绿。前端89项组件、4项Sites、生产构建和28项Chromium场景（50次合成变更）通过；净化ZIP 629文件，CRC及个人测试标识/密钥模式自查通过，离线6部分验收、0设备调用。正式程序与公开main没有改变。
