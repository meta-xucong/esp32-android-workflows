# M12 离线开发记录

基线 `de2bfad`，审查文档 `63ad133`。下列命令从项目根目录运行，使用已有虚拟环境，设置 `$env:PYTHONPATH=(Resolve-Path tests).Path` 和独立临时目录。各阶段有交叉用例，不累加为项目总数。只用合成数据和模拟接口，真实设备调用、发送、外部服务调用均为 0。未进入 M10.7 测量目录。

## M12.1

复现了中断后补到 2 条但汇总仍为 0，以及完成后重复读取。条件流程仅为可重算的本地步骤保存输入指纹，和步骤一起提交。保留旧文件，输入改变后另写 revisions 目录。已完成的普通流程复用摘要，显式补采、批次分段及提交授权保持独立。`conditional_skips` 包含 `time_deferred`，其余为数据条件不满足。

验收中原始补采、合并、JSON 与 Excel 均为 2 条。随后两次恢复新增读取 0。导表单独中断后重建无需重读。另覆盖旧库、跨分支配额、停止、模拟掉线和未知提交。

单进程定向回归连续两轮通过，每轮 22 项，分别用时 1.497 秒和 1.328 秒，无跳过。

```powershell
python -B -m unittest test_m121 test_m114 test_workflows test_publish.SubmissionTests.test_interruption_during_dispatch_survives_restart test_publish.SubmissionTests.test_v1_progress_opens_in_both_versions_and_claim_is_atomic test_operations.OperationsTests.test_port_change_only_on_failure_and_counters_accumulate_on_resume test_m113.RepairTests.test_stop_and_resume_reuses_the_first_read
```

## M12.2

修复旧版拒绝接续补采的问题。`repair 上一轮任务号 --limit 1` 按平台和作品引用继续。`source_run_id` 始终指首轮，`previous_run_id` 指输入任务。`initial_comments`、`added`、`cumulative_added`、`comments` 分别表示首轮、本轮净增、累计净增及当前总数。`remaining_targets` 只数尚未尝试的目标，`gaps` 还包括已尝试但未解决的缺口。无新目标时只导出，沿用输入编号，原始任务另起一轮仍可用。

同编号跨平台样本的缺口 2 → 1 → 0，第三轮读取 0。首轮报告逐字节不变。再测失败、重复编号、旧快照、文件占用、无可见文字、补采后独立归档。修复了 Windows 嵌套归档临时文件名过长。归档允许已结束且仍有缺口的只读补采，保留原有提交和未决动作排除条件。

单进程定向回归连续两轮通过，每轮 21 项，分别用时 3.036 秒和 2.701 秒，无跳过。

```powershell
python -B -m unittest test_m122 test_m113 test_quality test_m121.ResumeTests.test_resume_rebuilds_only_affected_outputs test_m103.StorageTests.test_dispatch_or_unknown_state_is_protected
```

## M12.3

旧工具将 1 秒且缺 24h 阶段的样本判为通过。`python tools/soak_report.py <只读副本> --scope long --json` 默认按完整长测判断。单独的 300 批用 `--scope quick`。保留 `source_status`，另给 `status` 与 `evidence`，无法确定提交时显示 unknown。快测的 13 个锚点与持续采样分开计算。对照 8h 至少 951 批、24h 至少 713 批、时钟、故障、数据库、调用和资源窗口重算结果。证据不足时退出码为 2。

合成完整序列和单独快测通过。短时、阶段缺失、时间跳变、末行截断、序号重复、故障和统计矛盾均不能通过。只读性覆盖文件字节及修改时间。未运行采样器，未读取实际长测，不代表 M10.7 验收结果。

单进程定向回归连续两轮通过，每轮 15 项，分别用时 0.628 秒和 0.639 秒，无跳过。

```powershell
python -B -m unittest test_m123 test_m111
```

## M12.4

复现旧计划数量变为 1、3 和早期活动计划被截断。新计划保存模板、业务参数、顺序、绑定版本，排除未声明的参数和连接信息。同名模板每份计划只存一次。模拟中旧计划 1、1，新计划 3、3，移除批次模板后原计划仍可恢复。旧计划标记 legacy，未创建的子任务仍需原预设文件。

`fleet-status --status active` 或 `--status interrupted` 优先定位计划，`--before 上页末条计划号` 翻页。24 份样本中最早创建的唯一活动项和待恢复项排在前两位。摘要以实际可见的最后一条生成游标。区分 QueuePaused、QueueTimeout、QueueCancelled、WorkerLost、WorkerTimeout 和 WorkerUnresponsive。可选 `worker_seconds` 到期后通知停止，默认宽限 5 秒。失去响应时协调器有界返回，工作线程仍持有计划内原队列的本地租约，退出前无法重派。已测停止窗口、同别名两计划隔离、失联后立即恢复和正常释放。未做多进程或强退压测。

单进程定向回归连续两轮通过，每轮 27 项，分别用时 7.155 秒和 5.327 秒，无跳过。

```powershell
python -B -m unittest test_m124 test_m112 test_m106.FleetTests.test_fleet_never_accepts_a_permit_and_config_drift_is_rejected test_m106.FleetTests.test_duplicate_profiles_are_isolated_from_other_queues test_m106.FleetTests.test_no_overtaking_bounded_concurrency_and_one_failure test_m115.SummaryTests.test_same_fleet_status_through_all_three_entry_points
```

## M12.5

[入口清单](../phoneflow/catalog.py)集中维护 7 个预设、入口、只读属性、摘要计数和编号。临时安装的 Skill、命令行和快捷入口对同一份完成及中断计划的业务状态、计数、恢复命令一致。Skill 禁止透传提交授权选项。测试前旧入口可转发该参数，新增时间和轮次字段未进入摘要，旧记录缺少能力标识。已补齐并保留 CLI 显式授权接口。

[场景回放组](../tests/replay_m12.py)复用了 14 项跨模块用例，包括空列表、重复卡片、相同前缀、广告与直播、布局缺字段、中文草稿清空、超时、掉线、文件占用、旧快照、独立归档、临时平台注册和撤除、未知提交。联测额外复现了循环中断后时间不足仍启动未完成项的问题。修复后 3 秒预算只复用既有结果，下一次充足预算下只执行剩余项。开发版 `1.1.0.dev1` 记录每次调用的产品版本、Git 提交和支持能力。见[接口、版本和回退](m12-usage.md)。

单进程定向回归连续两轮通过，每轮 34 项，分别用时 2.201 秒和 1.959 秒，无跳过。

```powershell
python -B -m unittest test_m125 replay_m12 test_m115 test_tasks.TaskTests.test_presets_cannot_publish_even_in_child_definitions test_m104.PlatformTests.test_registry_semantics_signatures_and_collections test_m106.FleetTests.test_two_board_sources_do_not_share_frame_ids test_m121.ResumeTests.test_saved_positions_reserve_budget_across_branches test_m121.ResumeTests.test_resume_rebuilds_only_affected_outputs test_m114.ReviewTests.test_five_per_source_two_follow_ups_and_rebuild
```

### 输出大小与查询成本

单进程 Windows 临时目录。以 UTF-8 紧凑 JSON 字节数计，包含编号及有限异常示例。时间取同一进程内 5 次中位数，单位为毫秒。均未创建真实子任务。

| 样本类型 | 项数 | 摘要字节 | 详情字节 | 摘要耗时 | 详情耗时 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 内存合成结果 | 10 | 578 | 2,611 | 0.022 | 0.012 |
| 内存合成结果 | 1,000 | 590 | 250,518 | 0.292 | 0.801 |
| 临时库按计划号查询 | 10 | 335 | 692 | 1.514 | 1.201 |
| 临时库按计划号查询 | 1,000 | 347 | 55,549 | 3.786 | 3.338 |

第一组使用 [M11.5 的 sample](../tests/test_m115.py) 和 `summary.compact`，仅含投影与序列化。第二组用 `fleet_store.create` 创建同一别名的模拟计划，交替将状态设为完成或失败，从 `fleet_store.status` 查询到序列化。这是 `12e06b5` 的历史基线。当时查询单份计划的摘要会先在 Python 中读入所有任务。输出大小基本稳定，查询耗时随任务数增长。后续优化的同机对照见下节。

## M12.5 后续优化　多设备计划直接汇总

`fleet-status FLEET_ID --summary`、`fleet --summary` 和 `fleet-resume --summary` 共用 [SQLite 查询](../phoneflow/fleet_store.py)。按计划号查摘要不再解码整份计划或创建所有子任务字典。SQLite 仍需按计划扫描作业、提取版本标志并统计状态。计数和限量示例处于同一读事务。完整明细、摘要和待恢复标识使用同一套子任务状态判定，覆盖子任务刚落库而调度器尚未记录结果的窗口。

- 只返回每种状态的总数、未知结果数、有效报告数和有序样本。第 1,000 项有未知结果时，即便它在前三项异常之外，摘要也不建议续跑。测试中的 1,000 项计划有 999 个报告路径、3 种状态，SQLite 向 Python 返回不超过 11 行，包含计划元数据、3 组计数、最多 3 项异常和 3 条路径。
- 只读状态查询不会建立空库或升级旧库。恢复操作只读取待办位置和已存在的子任务编号，有待办时才为调度加载原计划。修复已完成计划在恢复时将自身持有的锁误认作旧进程仍在运行的问题。
- [专门用例](../tests/test_fleet_summary.py)覆盖摘要与详情精简后的 JSON 字节一致性、边读边写、停止及失效标记、旧计划、无效路径、未知状态和三入口行为。定向回归连续两轮各 36 项通过，耗时 3.107 秒、3.365 秒，无跳过。

```powershell
$env:PYTHONPATH = (Resolve-Path -LiteralPath tests).Path
python -B -m unittest test_fleet_summary test_m115 test_m125.EntryTests.test_same_interrupted_result_through_three_entries test_m124 test_m112.FleetRecoveryTests.test_crashed_owner_and_stale_stop_token test_m112.FleetRecoveryTests.test_same_alias_in_two_plans_has_separate_stop_scope test_m112.FleetRecoveryTests.test_single_child_recovered_manually_is_not_dispatched_again test_m112.FleetRecoveryTests.test_unknown_gesture_not_repeated_on_resume test_m112.FleetRecoveryTests.test_stop_between_claim_and_launch_does_not_issue_a_task test_m112.FleetRecoveryTests.test_interrupted_before_result_recorded test_m112.FleetRecoveryTests.test_disconnected_queue_and_other_device
python -B tools/bench_fleet_summary.py
```

[测量脚本](../tools/bench_fleet_summary.py)使用隔离临时库，单进程交替运行两种方法，每种预热后各计时 6 次。下表保留两次独立运行的中位数，单位为毫秒。每组从同一版程序的按编号状态查询开始，包含连接、投影和 JSON 序列化。对照方法先读取完整详情再精简。第三组含 1,000 条模拟子任务记录，500 条成功报告、500 项超时。没有实际执行这些作业。

| 样本 | 对照耗时（两轮） | SQL 耗时（两轮） | 对照 Python 峰值字节 | SQL Python 峰值字节 | 两种摘要字节 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 10 项，仅状态 | 1.638 / 1.797 | 2.476 / 2.976 | 8,353 | 5,500 | 335 |
| 1,000 项，仅状态 | 6.048 / 6.666 | 4.664 / 5.485 | 782,138 | 5,380 | 347 |
| 1,000 项，含子任务和报告 | 9.739 / 11.550 | 8.517 / 10.995 | 929,120 | 6,493 | 744 |

千项样本的 Python 峰值分配下降约 99.3%。10 项样本的 SQL 固定开销约多 0.8 至 1.2 毫秒。峰值用 `tracemalloc` 单独测量，不含 SQLite 原生内存、文件缓存或进程整体占用。没有测量命令行启动耗时、模型费用或大规模并发吞吐。

### 配套材料与待验收边界

`python -B tools/check_materials.py` 覆盖 44 份文档、25 个动作、16 份工作流、41 个步骤、7 个预设，以及样例、事件、TOML 和 SQL。检查仅用于开发和 CI。

本阶段未运行 M10.7 查看器读取实际样本，未执行全量回归、WSL、构建、真实强退或多进程压力、真机或板卡验证。既有安装与后台任务不变，未接入 AI 自动回复。后续[五项离线改进](m12-wait-plan.md)已完成。M10.7 已主动停止，M11 回归及 [M12.6](m12-plan.md) 留待后续测试阶段。
