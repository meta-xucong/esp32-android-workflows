# M19 离线开发记录与验收

**当前范围**　M19.1 至 M19.7 已有本机实现，M19.8 留待恢复真机测试。用户通过正在工作的 Codex 会话组织语义筛选和拟稿。没有后台代理、自动发言、联网知识库、固件变更或长时间压测。

| 阶段 | 主要交付 | 离线覆盖 |
| --- | --- | --- |
| M19.1 | [来源与能力](../../phoneflow/assistant/sources.py) | [动作、预设、重复编号、父评论、账号归属、微信范围](../../tests/test_m191.py) |
| M19.2 | [人设和任务](../../phoneflow/assistant/records.py)、[知识查询预留](../../phoneflow/assistant/knowledge.py) | [临时指令、删除和快照、并发版本、微信不复制](../../tests/test_m192.py) |
| M19.3 | [Skill](../../skills/phoneflow-android/SKILL.md)、[本机 API](../../phoneflow/assistant/api.py) | [跨目录安装运行、中文管道、限量、权限、原材料移走](../../tests/test_m193.py) |
| M19.4 | [通用候选排序和批次提交](../../phoneflow/assistant/decisions.py) | [跨批排序、异常隔离、全不选、已处理项不重做](../../tests/test_m194.py) |
| M19.5 | 按上下文收取外部成稿，保留待确认事实 | [多类输出共存、只分析不可变成拟稿、拒收换目标](../../tests/test_m195.py) |
| M19.6 | [历史与防重复](../../phoneflow/assistant/history.py)、暂停、恢复、修改和忽略 | [并发写入、迟到结果、补充不挤掉其他草稿、未知提交](../../tests/test_m196.py) |
| M19.7 | [助手面板](../../console/src/Assistant.jsx)和[本机服务](../../phoneflow/console/assistant.py) | [HTTP、私有范围、同名设备重配和旧待办](../../tests/test_m197.py)及[前端组件](../../console/tests/assistant-ux.test.mjs) |
| M19.8 | 后续真机验证 | 未开始。恢复后先验证真实报告与账号绑定，再做只读定位。任何外发须另行授权，助手面板保留草稿不会外发 |

## 开发阶段的定向验证

下列为开发时的记录，发布前已另做[全量离线检查](audit.md)。两次覆盖的用例有重合。

- 最终版 M19 专项 29 项连续两轮通过。原有控制台与连接相关 32 项，既有 Skill、M5、M7、M11.5、M12.5 和微信会话相关 59 项，评论模式相关 15 项通过。前端共 32 项交互和 4 项打包测试通过，生产构建成功。共 171 项，重复运行不重复计数。这些是定向离线回归，没有执行全仓全量和真机测试。
- 材料检查发现 14 处工作流步骤已经使用每篇采集条数，原动作目录遗漏声明。已给 xhs.review、douyin.review 和 douyin.interests 补充可选的 comment_limit，保留旧的默认行为，并增加断言。文档链接、动作、预设、工作流和独立助手数据库结构检查通过。
- 本机 Skill 已用安装器更新并通过校验。从独立临时工作目录以合成的售后体验报告走一遍，当前 Codex 会话按目标阅读 8 条评论，选出 2 条，另 1 条候补、5 条略过。拟好 2 份草稿，提交记录 0 条。仅验证本次任务交接，不代表其他业务场景的语义准确率。
- 浏览器使用独立端口、临时数据库、虚构设备资料和禁止 ADB 的适配器。验证了暂停和允许继续、切换待办、修改保存后重新查看、补充信息、只重开一条拟稿和偏好查看。发现合计容易混淆后，把列表的待补充条数与待看草稿份数分开，并压缩了低高度桌面留白。真机控制台没有样例入口。
- 工作目录中原有服务没有被重启。已启动的旧 Python 进程不能靠刷新页面加载新增后端。新版前端根据服务能力显示“我的助手”，以免旧服务出现无效入口。

## 复测方法

在项目根目录使用项目虚拟环境运行。示例仅使用隔离目录和离线测试数据，无需配置手机。

```powershell
.venv/Scripts/python.exe -B tools/check_materials.py
.venv/Scripts/python.exe -B -m unittest discover -s tests -p "test_m19*.py"
.venv/Scripts/python.exe -B -m unittest discover -s tests -p "test_console*.py"
.venv/Scripts/python.exe -B -m unittest discover -s tests -p "test_comment_modes.py"
$env:PYTHONPATH = "tests"
.venv/Scripts/python.exe -B -m unittest test_skill test_replies test_publish test_m125 test_m115 test_wechat_dialog
npm.cmd --prefix console run test:ux
npm.cmd --prefix console run build
npm.cmd --prefix console run test:sites
```

## 升级与回退

- 新版 Skill 使用项目路径标记定位仓库，私有标记不进入源码。项目根目录运行 `.venv/Scripts/python.exe tools/install_skill.py` 可更新同一项目拥有的本机副本。不要覆盖其他项目同名 Skill。CLI 与网页使用同一工作目录时共享结果。
- M19 独立创建 `.local/assistant.sqlite3`。需要迁移时先停止相关写入，使用 SQLite 一致性备份，连同原进度库及所需本机报告保存在私有位置。原报告导出或归档不等于备份助手库。生成内容和人设不得进入公开发布包。
- 回退时先让智能任务停止接收新结果，保留两个库和原报告，恢复之前的源码、前端构建和 Skill 副本。M19 没有修改原数据库的表结构。旧版本忽略新增的账号别名快照。不要因为版本切换而重放外发请求。

[使用说明](usage.md) · [接口说明](contracts.md) · [后续规划](future.md)
