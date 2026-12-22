# M10.7 长测期间的五项离线改进

2026 年 12 月 21 日 · 五项均已从 `601e17b` 开始顺序开发并完成两轮定向复测。交叉复测另跑两轮。[M12.6](m12-plan.md) 后置，功能开发优先。参见[使用说明](m12-usage.md)和[验收表说明](acceptance.md)。

## 本轮能验证哪些能力

| 对象 | 已有证据 | 仍需单独验证 |
| --- | --- | --- |
| 电脑端程序 | [M10.7 候选版](release-m10.md) `d0a65a8` 通过 300 批快测，实际运行调度器、SQLite 存储和 Excel 导出，应用内容与掉线由程序模拟 | [8 小时段主动停止、24 小时段已取消](m10-progress.md)，没有完整长测结论 |
| 电脑与 ESP32 | [M9.6 实物测试](m96-recovery.md)记录一次拔插后约 6.9 秒重开同一串口，短按一次触发一个任务 | 板卡长期在线、串口换号和多次拔插后的漏触发、重复触发要另测 |
| 电脑与手机 | [M9.6](m96-recovery.md)测过无线调试重连，[M9.7](m97-stress.md)做过只读采集 | 新版本在真实 App 中读取、停止、续跑和多机互不影响的结果仍待验证 |
| 后续软件版本 | [M11](m11-progress.md) 和 [M12](m12-progress.md) 已有定向测试。单个多设备计划的状态摘要已改为数据库直接汇总 | M11 和 M12 各自的全量回归、并发故障与规模测试 |

[长测脚本](../tools/soak_offline.py)每批模拟 12 篇作品。正常批预期 384 条评论。每第五批注入一次可恢复的搜索超时和一次持续读取失败，预期留下 352 条评论和 1 处缺口。长时段从首批起每小时还会模拟异常退出、掉线续跑、导表被占用和多进程争用。故意留下的缺口计入预期结果，不能据此推算手机操作失败率。

## 已交付的五项工作

| 顺序 | 目标与证据 | 轻量验收方式 |
| --- | --- | --- |
| 1 · 补采与重导 | [补采逻辑](../phoneflow/repair.py)在没有新目标时沿用原编号，但返回的轮次会增加。区分本次调用的工作量和最后一次实际补采记录 | 两轮补齐后再请求一次，仍属于第 2 轮，本次尝试和净增均为 0。保存记录、重导表和独立归档中的轮次及累计量一致。加测零预算与只有失败目标的情况 |
| 2 · 列表翻页 | [计划列表](../phoneflow/fleet_store.py)按活动状态优先排列。翻页期间状态变化会移动上一页的末项。保留旧版 `--before`，为自动翻页提供稳定顺序或明确的刷新提示 | 3 份计划每页 1 份，跨页完成、停止、插入新计划分别演练。静态结果无重无漏，变化时能继续或明确提示刷新。限制刷新次数，无需轮询 |
| 3 · 单任务摘要 | [状态和统计](../phoneflow/tasks.py)的精简入口仍可能先读取完整分项、执行历史和动作详情。沿用现有输出字段，将计数和有限异常示例提前到查询阶段 | 用 10 和 50 个合成分项对照旧逻辑。摘要计数一致，示例数量有上限，完整详情仍可查，正文和地址不进入摘要。记录读取行数、返回字节和 Python 峰值分配 |
| 4 · 设备事件回放 | 用[模拟传输](../tests/test_recovery96.py)组合断线、旧半帧、换端口、重复按键、停止和重连事件。先对照已有测试，只补缺少的跨步骤组合 | 旧事件不能启动新任务，一次有效短按最多启动一次，停止只影响原任务，其他队列可继续。结果未知的提交不重发。记录中标明模拟来源 |
| 5 · 验收准备 | 复用[长测报告](../tools/soak_report.py)和[交付检查](../tools/check_release.py)，准备分版本对比模板、旧库最小样例和回退用例 | 用合成文件覆盖通过、中断、样本缺失、旧版字段缺失。表中分列版本、提交、环境、时长、通过、失败、跳过和未测，缺失证据不得当作通过 |

## 定向复测结果

在独立工作区、临时目录和本地合成数据上逐项复测。各组有重叠，均无失败和跳过，不合计为独立用例总数。零真实手机、板卡、发布和外部服务调用。未打开 M10.7 的运行目录、未改动 M11 基线、未启动正式验收或 AI 自动回复。

| 顺序 | 提交 | 每轮通过 | 两轮用时（秒） | 交付结果 |
| --- | --- | ---: | --- | --- |
| 1 | `3b681d9` | 17 | 4.087 / 4.288 | 无新目标时保留原始轮次与逐行净增，零预算不消耗目标 |
| 2 | `a49c5c4` | 35 | 2.605 / 2.249 | 新游标在状态或筛选变化时显式要求刷新，静态翻页保留旧查询方式 |
| 3 | `ca137ca` | 39 | 2.603 / 2.338 | 精简查询用只读连接，保留旧库兼容和完整明细，快捷入口可显示缺少部分指标的旧记录 |
| 4 | `3f77b1a` | 29 | 1.356 / 1.503 | 发现并修复旧序号和已替代上电标记误启动，覆盖两个模拟来源、换号、忙时短按和关联停止 |
| 5 | `a5e819a` | 17 | 0.514 / 0.438 | 分版本对照工具、交付 JSON 输出、旧库副本演练。交付命令用模拟结果测试 |
| 交叉复测 | `a5e819a` | 38 | 3.993 / 4.002 | 在同一版本复测本轮涉及的六个测试模块 |

### 单任务小样本对照

最终代码上连续运行两次[测量脚本](../tools/bench_task_summary.py)。两轮各项结果相同。箭头左侧是完整查询后精简，右侧是直接查询摘要。行数统计从 SQLite 返回 Python 的行，包括连接查询，不能等同于 SQLite 内部扫描量。字节数是紧凑输出，两种路径返回内容一致。

| 分项 | 查询 | 读取行数 | Python 峰值分配（字节） | 输出（字节） |
| ---: | --- | ---: | ---: | ---: |
| 10 | 未保存汇总的批次 | 13 → 6 | 18,691 → 8,843 | 371 |
| 10 | 已保存状态 | 3 → 7 | 18,539 → 8,584 | 479 |
| 10 | 执行统计 | 34 → 3 | 18,427 → 6,736 | 208 |
| 50 | 未保存汇总的批次 | 53 → 6 | 18,347 → 8,547 | 376 |
| 50 | 已保存状态 | 3 → 7 | 18,283 → 8,328 | 484 |
| 50 | 执行统计 | 154 → 3 | 18,219 → 6,520 | 208 |

已保存状态原先用一行传输整份分项 JSON，现在按类别和异常分行。小样本下 Python 内存分配下降，仍会在数据库内部处理全部记录。`tracemalloc` 不含 SQLite 原生内存、进程整体占用或系统缓存。暂未评估真实端到端速度。

### 离线复测命令

从独立开发工作区运行，使用已有虚拟环境及独立临时目录。前五条测试命令对应五个阶段，第六条为交叉复测。

```powershell
$env:PYTHONPATH = (Resolve-Path -LiteralPath tests).Path
python -B -m unittest test_m122 test_m113
python -B -m unittest test_fleet_pages test_m124 test_fleet_summary test_m115
python -B -m unittest test_task_summary test_m111.SummaryTests test_m115 test_m125.EntryTests.test_same_interrupted_result_through_three_entries test_fleet_pages test_fleet_summary
python -B -m unittest test_button_replay test_buttons test_recovery96.HotplugTests test_recovery96.WirelessTests.test_nonrepeatable_unknown_and_healthy_path_do_not_wait test_m106.FleetTests.test_two_board_sources_do_not_share_frame_ids test_m112.FleetRecoveryTests.test_unknown_gesture_not_repeated_on_resume test_m112.FleetRecoveryTests.test_disconnected_queue_and_other_device
python -B -m unittest test_acceptance test_legacy_rollback test_m111.ReportTests test_m123.EvidenceTests.test_full_minimum_counts_and_wall_time test_m123.EvidenceTests.test_quick_requires_sparse_anchors_and_explicit_version_is_preserved test_m123.EvidenceTests.test_explicit_quick_cannot_be_mistaken_for_long test_publish.SubmissionTests.test_v1_progress_opens_in_both_versions_and_claim_is_atomic
python -B -m unittest test_m122 test_fleet_pages test_task_summary test_button_replay test_legacy_rollback test_acceptance
python -B tools/bench_task_summary.py
```

## 修复前的边界情况

以下为 `601e17b` 的复现记录，使用隔离临时库和本地合成数据。

- 复用 [两平台各一条缺口的样例](../tests/test_m122.py)。每次补一个目标，第 2 轮累计 2 条、剩余 0。继续请求时仍用同一任务编号，回报第 3 轮。用该编号直接重导又显示第 2 轮。两次总数均为 2，未观察到重复采集。
- 创建 3 份单任务计划，最早一份待恢复，其余两份已完成。首页显示待恢复计划和剩余 2 份。将该计划改为完成，再沿用原游标，下一页返回 0 份。重新列出仍有 3 份。现有[操作说明](m12-usage.md)建议状态变化后从首页刷新，自动翻页需要能识别这种情况。

## 后续安排

- **功能优先**　以上五项在独立开发目录中完成，测试使用临时数据库和合成输入。后续开发继续遵循[开发规则](../AGENTS.md)，正常路径直接执行，出错才局部纠偏。
- **测试后置**　M10.7 已按要求停止，M11 自动验收已暂停。保留正式验收工具和原始记录。全量回归、并发、迁移及性能验收均单独安排。
- **另行安排硬件测试**　可先单独连接 ESP32，用原有测试固件和本地离线任务记录在线时长、意外断开、重连耗时和按键漏触发、重复触发。静默监听时长与有响应的实测次数分列。随后再安排 M10.8 和 M12.7 手机只读测试。各项独立报告，不发送消息、评论或回复。
