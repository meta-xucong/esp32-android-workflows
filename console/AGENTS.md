# Prototype Instructions

## 首要交互规则

默认面向从未接触开发的普通用户。遵守[项目基本开发规则](../AGENTS.md)和[控制台易用性方案](../docs/console-ux/README.md)。旧稿中的工程术语和参数排列不作为新交互的依据。

- 先写出用户要做的一件事、最少需要提供的内容、完成后得到什么，再决定页面结构。禁止按接口字段批量生成默认表单。高级设置折叠，保留原有自定义值。
- 标题和按钮用日常中文，明确对象与结果。只展示真实手机和真实任务，不提供试用、模拟按键或样例任务。手机连接和锁屏状态、任务影响与对外发送范围必须一眼可见。关键动作不能只用图标或颜色表达。
- 所有操作按第一次使用验收。找上次的内容时用平台、搜索词、时间、手机名称和实际条数帮人认出来。让用户用“昨天那份”“小红书那次”就能说清，不得要求抄编号、找文件或理解程序内部状态。
- 为首次打开、运行、停止、部分完成、失败和完成设计下一步。仅展示当前确实可用的操作。评审时从空白状态走到结果，常用路径应无需配置知识、术语解释或额外确认。

- 小红书、抖音和微信是三个平级入口，保留独立的动作按钮，禁止在并列选择间用箭头、步骤或连线。小红书、抖音各自查找与查看结果，不新增对比、合并报告或双平台新任务入口；旧历史和已保存模板保持兼容。首页每个平台只突出搜索和记录。快捷搜索默认只填关键词，数量和高级条件收起；平台记录不再让用户在多个列表间切换，先展示有内容的结果。
- 任务设置用“每篇最多”和“合计最多”，结果用“这篇采到”“本次共采到”和“平台显示共”。同一页要能看懂总数怎么算，筛选后仍标明整份报告的范围。测试多篇相加、不足目标、暂未读到、跨平台、旧记录、小窗口和断连状态。
- 手机不可用时阻断界面，保留检测与紧急停止。不能通过关闭提示或旧链接绕过。重连只恢复操作权限。发起任务后才唤醒手机，确认解锁再开始。密码输入框独立于任务表单，不缓存密码。多台设备不得自行换机。

## 遥控器首页（2026-12-24）

首页仅保留手机遥控器必须的信息：已添加/已连接手机、当前选中设备及状态、这台设备正在做什么、停止/看进度、三个平台的常用入口。多机时显式选择并可随时切换；断线、锁屏、换页或服务状态未知都不替换原选设备。平台页和启动任务继承选中设备，历史任务保持原设备。
授权、联系人、模型、按键、知识库、任务编排、详细历史记录及其他复杂内容统一进默认收起的高级菜单，首页不另造管理后台。沿用已确认的白色科技视觉；桌面和窄屏均保持清楚的文字状态及可点击区域。

## Visual style and development

- 智能任务的主入口在 Codex。控制台让用户看懂进度、待决定的原因、草稿与发送的区别，支持暂停与处理例外。不复制聊天窗口，不展示模型、分值、内部编号、原始事件和未接入的知识库设置。沿用现有断连阻断与设备范围。

新版默认采用用户已确认的深色 ESP32 Spectrum 科技风，并保留浅色切换。首页用芯片主视觉、电路光流和三种应用各自的发光玻璃图形；保留精确中文排版、清晰状态、紧凑控件及遥控器新导航，而非回到旧双栏布局。装饰不得冒充设备、进度或硬件读数；暂停动效和系统减少动效不得禁用正常操作。Serve the built app with the local Python controller. Keep device operations out of the frontend.

Run the local server yourself and open the preview in the browser available to this environment. Do not give the user server-start instructions when you can run it.

Before making substantial visual changes, use the Product Design plugin's `get-context` skill when the visual source is unclear or no longer matches the current goal. When the user gives durable prototype-specific design feedback, preferences, or decisions, record them in `AGENTS.md`.

When implementing from a selected generated mock, follow the approved visual direction for layout, component anatomy, spacing, color and typography. Apply the beginner-first rules above to the wording, hierarchy and interaction flow.

Build app UI in `src/`. Keep `.openai/hosting.json`, `worker/index.js`, `scripts/prepare-sites-build.mjs`, and `tests/sites-worker.test.mjs` intact so the same local prototype can be handed to Sites. Before a Sites handoff, run `npm run build` and `npm run test:sites`; the build must leave `dist/client/index.html`, `dist/server/index.js`, and `dist/.openai/hosting.json`.
