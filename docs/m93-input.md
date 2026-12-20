# M9.3 · Android 中文输入

小红书与抖音的 `comment`、`reply` 共用同一条输入路径。正文含中文时，电脑把 UTF-8 文本交给手机上已有的 UI Automator。程序通过 [Android 的 ACTION_SET_TEXT](https://developer.android.com/reference/android/view/accessibility/AccessibilityNodeInfo.AccessibilityAction#ACTION_SET_TEXT) 写入当前获得焦点的空编辑框。输入动作不点击发送，不切换输入法，不改剪贴板，也不安装应用。

## 在已配置的手机上复测

本页的 `input-test` 只操作系统设置。小红书和抖音的评论框与回复框测试使用 [M9.4 独立草稿命令](draft-test.md)。

手机解锁后停在桌面。准备好[本地 ADB 配置](device.md)和下方可选组件，再从项目根目录运行。

```powershell
.\.venv\Scripts\python.exe -m phoneflow input-test --configured
```

这是一条独立诊断命令。它只打开 Android 系统设置搜索框，逐条写入 5 个固定样本。每次读回一致后清空，再确认已清空。全部通过后返回桌面。没有任意文本或目标参数，也不执行搜索确认、发布、回复。设置页面可能随输入实时显示匹配项。

| 样本 | 覆盖内容 |
| --- | --- |
| 青山微风 | 常用汉字 |
| 你好，世界！ | 中文标点 |
| 城市骑行 ESP32 42 | 中英文、数字、半角空格 |
| 空　格 “引号” & %s | 全角空格、引号、特殊符号及原样保留的 `%s` |
| 夜空🌙 | 基本多文种平面以外的字符 |

成功时返回 `{"status":"completed","passed":5,"total":5}`。测试期间请让该手机空闲。遇到占用、取消、超时或无法写入时停止本次诊断并释放设备。若中途被打断，搜索框里可能留下最后一个测试样本。

## 构建一次

已有 `.local/input/phoneflow-input.jar` 时可直接运行。更换电脑或更新 [Java 源码](../android/input/FocusedInput.java) 后重新构建。只做离线回归、阅读、采集、微信分享或 ASCII 输入时不需要这个组件。

在 PATH 中提供 JDK 17，或给[构建脚本](../tools/build_input_helper.py)加上 `--java-home` 和 JDK 所在目录。以下命令会从 [Android 源码库](https://android.googlesource.com/platform/prebuilts/sdk/+/3af7c93524be6f51e092b87b17f009f13ee98b43/35/public/) 和 Google Maven 取得编译所用的 API 35 接口及 R8 8.7.18。工具只在显式构建时下载，按固定摘要复用本机缓存。

```powershell
.\.venv\Scripts\python.exe tools/build_input_helper.py --fetch-sdk
```

已有工具时可完全离线编译。将 `--platform` 指向含 `android.jar`、`uiautomator.jar` 和 `android.test.base.jar` 的目录。后者也可以放在该目录的 `optional` 下。`--d8` 指向 [D8](https://developer.android.com/tools/d8) 或 R8 的 jar。下例使用构建脚本缓存的文件。

```powershell
.\.venv\Scripts\python.exe tools/build_input_helper.py --platform .local/input/sdk-35 --d8 .local/input/sdk-35/r8.jar
```

## 执行范围与限制

- [评论适配器](../phoneflow/adapters/composer.py)沿用 M5 的本地授权、作品和回复目标定位、草稿处理、提交记账。输入完成后仍由原工作流决定是否提交。指定回复仍需要原评论引用和匹配的回复对象。
- 单行可打印 ASCII 继续使用 `input text`，保留原有的 `%s` 限制。含非 ASCII 字符时使用[独立输入组件](../phoneflow/device/text_input.py)，支持单行可打印文字及全角空格。拒绝空白正文、换行、控制符和零宽连接符等不可打印字符。部分组合表情因此不支持。
- 每次中文写入只发起一条 ADB 命令。测试代码通过标准输入传入，在手机私有临时目录中运行，退出时删除本次临时文件。正文经标准输入直接交给组件，既不拼进命令行，也不随 jar 写入设备文件。应用本身可能保留草稿。当前目标不匹配、失去焦点、密码框或已有草稿时停止本次写入。写入失败不降级为盲打，不重发，不阻塞独立步骤。
- 正常写入沿用既有页面读取次数。只有 `input-test` 会额外读回并清空样本。它仅允许系统设置搜索框，有些系统没有对应入口或使用不同控件。旧版 `uiautomator runtest` 在本机可用，其他 Android 版本或定制系统可能不提供。
- 可通过移走电脑上的 `.local/input/phoneflow-input.jar` 停用中文组件。授权、采集、数据库和进度格式没有变化。回退至 M9.2 也无需迁移数据。

## 已测范围

一台 Android 15 手机上，首次定位只覆盖 `EditText`，未找到系统搜索使用的 `AutoCompleteTextView`。补充适配后首轮 5 项通过。再把诊断限定到系统搜索控件，连续三轮共 15 项通过。最后检查未发现本次工具的残留目录。

[传输与诊断回归](../tests/test_text_input.py)和[四条工作流回归](../tests/test_composer.py)使用合成数据。小红书和抖音的实际评论框、指定回复框以及真实发布均不在本次真机验证范围内。任何真实提交仍须获得当次明确授权，详见 [M5 提交说明](publishing.md)。

| 错误 | 处理 |
| --- | --- |
| `InputHelperUnavailable` | 生成本地 jar 后再运行。此时尚未进入评论页面 |
| `SettingsSearchUnavailable` | 当前系统没有可用的标准设置搜索入口，本次诊断结束 |
| `EditorUnavailable` | 输入组件找不到可写空框，系统拒绝执行，或测试样本未按预期读回和清空。保留现场，避免误清其他草稿 |
| `DeviceBusy` | 已有前台任务占用该手机，等任务结束后按需复测 |
| `DeviceOffline`、`CommandTimeout` | 参见[连接及恢复](device.md)。若编辑框已有草稿，先确认来源 |
