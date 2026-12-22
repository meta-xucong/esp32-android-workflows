# M12 离线使用、升级与回退

本地开发版本 `1.1.0.dev1`。[分阶段回归](m12-progress.md)和[后续验收](m12-plan.md)分开记录。下列示例从仓库根目录运行，仅使用合成数据。所有后续命令都沿用同一个工作目录。

## 一次执行和恢复

```powershell
$work = '.local/m12-demo'
python -m phoneflow quick bounded_review --work-dir $work --summary
python -m phoneflow history --work-dir $work --limit 5 --summary
```

把命令中的 `RUN_ID` 换成返回的 `run_id`。只有任务中断、需要重建文件或明确要求继续补采时才调用相应命令。

| 目标 | 命令 | 行为 |
| --- | --- | --- |
| 恢复中断项 | `python -m phoneflow resume RUN_ID --work-dir $work --summary` | 复用完成项和已花费的数量配额。重新评估暂缓的分支。未完成循环在时间仍不足时保持中断 |
| 重建文件 | `python -m phoneflow export RUN_ID --format xlsx --work-dir $work` | 只读已保存数据，另写新文件。可换成 `json` |
| 处理首批缺口 | `python -m phoneflow repair RUN_ID --limit 1 --work-dir $work --summary` | 只选择原平台内可定位的作品，首轮报告不改动 |
| 继续上一轮 | `python -m phoneflow repair REPAIR_ID --limit 1 --work-dir $work --summary` | 用上一次返回的补采任务编号。没有新目标时只重导，沿用编号 |
| 查询执行环境 | `python -m phoneflow stats RUN_ID --work-dir $work --details` | `requires` 为任务需要的能力，`attempts` 每次记录版本、提交和运行器支持的能力 |

已完成普通工作流直接返回已有结果。重建选择 `export`，新增观察选择 `repair` 或 `recollect`。摘要中的 `conditional_skips` 包含 `time_deferred`。暂缓分支在任务正常结束时可留下缺口。需要补足时显式启动补采。原报告仍保存在原位置。条件流程对本地合并和导出步骤保存输入指纹，输入变化才重算，已有文件的新版存入 `revisions`。未确认动作不自动重发。

每轮按首轮任务、平台和作品引用区分目标。`previous_run_id` 是输入任务，`source_run_id` 是最初来源。遇到歧义、缺定位信息或持续失败时保留决定及轮次。`remaining_targets` 是尚未处理的数量，`gaps` 是所有未解决的作品数，二者可以不同。`remaining_targets=0` 时无需沿同一条链重复补采。用首轮编号重新开始会得到独立观察。`initial_comments`、`added`、`cumulative_added`、`comments` 分别为首轮条数、本轮净增、累计净增、当前总数。有可靠评论编号时去重，缺编号时按原规则保留。Excel 的补采记录和同目录的 `repair.json` 可核对逐项原因。归档只需最后一轮的独立副本。

没有新目标或数量预算为 0 时，`repair` 只重导，沿用任务编号。已有补采记录时保留上次真实轮次和来源链。首次请求就没有可执行目标时轮次为 0。本次调用的 `attempted` 和 `added` 均为 0。`export`、Excel 和 `repair.json` 保留上次实际执行的补采记录和该轮净增。

## 单任务摘要

`status RUN_ID --summary`、`status --active --summary` 与 `stats RUN_ID --summary` 使用只读 SQLite 快照。按设备筛选仍有效。保存过的分项以该任务的快照为准，进行中或意外中断且未保存汇总的批次从分项表统计。活动列表最多展开 5 项，每项最多给出 3 个异常示例，全部分项参与计数。统计缺失的执行次数单列，不能用 0 毫秒代替未知耗时。`--details` 仍提供完整历史。

## 多设备计划

```powershell
python -m phoneflow fleet examples/fleet.json --work-dir $work --summary
python -m phoneflow fleet-status --work-dir $work --summary
python -m phoneflow fleet-status --status interrupted --work-dir $work --summary
python -m phoneflow fleet-status FLEET_ID --work-dir $work --summary
python -m phoneflow fleet-status FLEET_ID --work-dir $work --details
```

把 `FLEET_ID` 换成返回的 `fleet_id`。按编号查进度时，`--summary` 在同一个 SQLite 读事务里汇总所有状态，只返回最前面的三项异常和三条有效报告路径。`other_issues` 是省略的异常数，`report_count` 是有效报告总数。即使未知结果出现在示例之外，也会抑制自动续跑提示。`fleet` 和 `fleet-resume` 的摘要共用这条查询。Skill 和 Windows 快捷入口默认使用摘要。命令行不加输出选项时保留完整明细。

状态查询用只读连接，不初始化数据库。没有计划记录时列表为空。单独查询不存在的编号仍返回查找失败。数据库仍需统计该计划的所有作业。小计划有固定的 SQL 开销，详见[对照测量](m12-progress.md)。

- [计划样例](../examples/fleet.json)默认模拟。模板及业务默认值在创建时冻结，单份计划共享相同模板。绑定版本独立保留。端口变化仍由设备层恢复，无法确认原绑定时暂停。`snapshot_mode=legacy` 表示旧计划，已创建任务沿用各自快照，尚未创建的任务仍依赖旧模板和原配置。
- `active` 表示调度器仍在执行，`status` 表示业务状态。活动、待恢复、其余历史依次排列，同组内新的在前。列表显示 `total`、`active_count`、`interrupted_count`、`matched_count` 和 `remaining_count`。按 `--status active`、`running`、`stop_requested`、`interrupted`、`completed` 或 `partial` 筛选。
- 自动翻页保持筛选和工作目录不变，传入上页返回的 `--cursor NEXT_CURSOR`。分页依据是匹配的计划编号、顺序、状态和筛选。仅分项进度变化不要求刷新。若得到 `refresh_required`（退出码 2），丢弃旧分页结果，从首页重新列出一次。再次失效就结束本次列表查询，保留任务进度。旧版 `--before NEXT_BEFORE` 仍只按编号定位，适用于静态列表。两种参数不能一起使用。
- 只控制指定计划时用 `fleet-stop FLEET_ID` 或 `fleet-resume FLEET_ID`，加同一 `--work-dir`。排队超出 `queue_seconds` 的未创建任务记为 `QueueTimeout`。`QueuePaused` 表示尚在队列，`QueueCancelled` 表示本次执行被取消。`WorkerLost` 表示执行线程异常退出。工作时限 `worker_seconds` 可选，默认按设备运行时限加 30 秒，模拟默认 210 秒。到期通知停止，记为 `WorkerTimeout`。再等 5 秒仍未响应时协调器返回 `WorkerUnresponsive`，原线程在退出前继续持有该计划内的队列租约，禁止同一队列重派。没有强杀线程。该行为只做过单进程模拟。

## 入口与扩展

[预设与摘要字段](../phoneflow/catalog.py)维护工作流、只读标记和支持的入口。命令行保留历史默认输出，`--summary` 返回有限字段，`--details` 在本机显示完整结果。Skill 默认摘要，Windows 快捷入口默认中文摘要，ESP32 只能触发已配置的只读预设。新增平台时扩展[平台表](../phoneflow/platforms.py)、适配器、工作流和动作契约，在目录中显式列出允许的入口。新增只读能力不会开放提交命令。Skill 拒绝传入提交授权文件。

开发检查用 `python -B tools/check_materials.py`。小型回放从仓库根目录运行，不连接手机。现有 Skill 无需改动，测试安装只写临时目录。平台卸载演练使用临时注册，退出后原流程继续可用。

```powershell
$env:PYTHONPATH = (Resolve-Path -LiteralPath tests).Path
python -B -m unittest replay_m12 test_m125
```

## 长测报告

M10.7 已主动停止，完整长测不再列入默认清单。需要查阅历史结果时，向离线工具提供状态文件和各阶段采样文件组成的只读副本。执行 `python tools/soak_report.py COPY_DIR --scope long --json`。单独验收快测用 `--scope quick`。默认范围为完整长测。原始状态保留在 `source_status`。完整通过需要三段齐全，`status=passed` 且 `evidence=sufficient`。历史数据没有提交号时显示 unknown。工具只读取副本，不启动采样。过期运行状态或不完整证据返回待确认，不能作为通过依据。[候选版规范](release-m10.md)列出原始目标和阈值。

## 升级与回退

1. 保持 M10 候选、M11 基线和 M12 开发目录分离。准备升级现有工作目录时，待该目录任务结束，再用 `python tools/backup_state.py --work-dir OLD_WORK_DIR` 备份 SQLite。另行保留原配置、报告和入口脚本。数据库备份含私有任务内容，不提交到仓库。
2. 新版使用独立目录和旧库副本。首次以可写方式打开会按需新增 `derived_inputs`、`run_builds` 和 `button_boots`。旧记录缺提交号显示 unknown，能力未知显示 null。工作区提交取代码加载时所在的 Git HEAD，不能证明没有本地修改。源码包由 Git 归档写入提交号。
3. 回退时使用匹配的旧程序、旧 Skill 和升级前目录或备份，保留新版目录以供导出。旧运行器可能忽略 `when`、`budget` 和 `max_items`，也可能无法解释冻结计划。切勿把依赖这些字段的新任务交给旧版续跑。跨版本取结果优先用新版导出静态文件。旧版回退、实际强退和完整打包验证安排在 M12.6。
