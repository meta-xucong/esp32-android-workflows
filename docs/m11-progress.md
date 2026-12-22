# M11 开发与定向测试记录

[离线计划](m11-offline-plan.md)以 M10 候选版 `d0a65a8` 为基线。开发和测试使用独立工作区与临时目录。下文的阶段结果仅覆盖指定离线用例。M11 自动回归已暂停，两轮全量回归、跨系统和高负载测试后置。真机与 AI 自动回复未接入。

## M11.1　中断统计和长测报告

- `python -m phoneflow.shortcut stats RUN_ID --work-dir WORK_DIR` 显示耗时覆盖的次数和未完成统计次数。只有中断尝试时显示暂无数据。保留 `python -m phoneflow stats` 的 JSON 接口。
- `python tools/soak_report.py MEASUREMENT` 读取 `status.json` 和各阶段的 `samples.jsonl`，可加 `--json`。使用时将 `MEASUREMENT` 换成测量目录副本。报告输出到标准输出，如需保留可重定向到副本外。命令按需执行，既不打开任务库，也不启动或停止测试。
- 显示状态更新时间和末次采样相对阶段起点的秒数。运行中快照超过采样周期加宽限时间（周期与 90 秒取较大值）标为待确认。状态来自文件，无法证明进程此刻仍在运行。快速阶段按每五批一次统计预期故障，长时阶段另与逐行注入标记比对。首尾采样值变化仅供观察，验收采用原脚本的窗口中位数。
- 返回码 0 表示运行中或明确通过，1 表示失败，2 表示已停止或待确认。自动化应读取 JSON 的 `status` 和 `current`。快速阶段单独通过只覆盖该阶段。损坏或尚未写完的记录会在报告中提示。
- [定向测试](../tests/test_m111.py)先复现只中断时的 `KeyError` 和混合耗时的统计范围问题。修复并补充合成快照测试，包含阶段交替、过期、缺失、末行截断、源文件不变、故障计数不符、最终状态及命令行。连同 M10.2 的异常退出统计用例，Windows 两轮各 9 项通过，0 跳过。未读取真实长测目录做报告测试。

回退时可直接停用[报告工具](../tools/soak_report.py)，旧命令和任务库格式不变。

## M11.2　多设备计划保存、停止和续跑

[调度器](../phoneflow/fleet.py)支持原来的只读预设和批量采集。首条命令每次都会创建一份新计划。恢复时使用原 `fleet_id` 和工作目录，直接调用最后一条命令。

```powershell
python -m phoneflow fleet examples/fleet.json --work-dir .local/fleet-demo
python -m phoneflow fleet-status --work-dir .local/fleet-demo
python -m phoneflow fleet-status FLEET_ID --work-dir .local/fleet-demo
python -m phoneflow fleet-stop FLEET_ID --work-dir .local/fleet-demo
python -m phoneflow fleet-resume FLEET_ID --work-dir .local/fleet-demo
```

- 默认离线。运行中可从第二个终端查最近 20 份计划的编号、模式和活动状态，`--limit` 可指定 1 到 1000。指定编号后返回原顺序的 `jobs`、已完成数 `completed` 和待办数 `remaining`。`partial` 表示有未完全成功项且无剩余待办，`interrupted` 表示有待办未处理。已结束的计划收到停止请求时返回 `not_running`。
- [本机存储](../phoneflow/fleet_store.py)在一个事务里保存计划与预留的子任务编号。仅在子任务已创建快照时显示 `run_id`。调度中断时用已落盘的子任务结果补齐记录。已完成、已跳过、失败或部分完成的子任务不整项重做。已记为未知的动作在子任务恢复时继续跳过。
- 一份计划同时只有一个调度器。每台设备按原顺序工作。整批停止使用本次运行专用的信号，停止派发并通知本批的活动任务。子任务在可取消的位置退出。单独停止子任务或设备掉线时，只暂停所属队列。Ctrl+C 中断调度时保留计划号，意外退出后可查最近计划。
- `queue_seconds` 的预算值保存在计划中，每次显式续跑重新计时。未创建子任务的排队项超限记为 `skipped`，后续续跑不再派发。已创建的中断任务按原编号和自身执行预算接续。
- 只有真实设备计划创建和续跑时才显式指定 `--configured`。原设备绑定固定，原配置暂时丢失或所属设备变化会暂停对应队列。首次创建时就无法确定归属的设备沿用原有的失败处理。查询和停止无需配置。未启动项使用已存的请求参数和启动时的本机预设默认值。工作目录含业务参数与配置路径，保留在本机。

### 轻量验收与回退

[新增 15 项定向用例](../tests/test_m112.py)在临时库模拟两台设备各三个任务，覆盖派发前、子任务创建后、结果回写前三处中断。另测计划文件缺失、重复续跑、跨计划停止隔离、排队超时、断线、绑定变化和未知手势。配置丢失时曾将待办误记为失败，修复后保留原队列。单独续跑完成的子任务在整批恢复时跳过。

Windows 上 M11.1 和 M11.2 联合定向测试连续两轮各通过 36 项，0 跳过。复现时在仓库根目录用独立虚拟环境运行。

```powershell
$env:PYTHONPATH = (Resolve-Path -LiteralPath tests).Path
python -B -m unittest test_m111 test_m102.StopTests.test_abandoned_generation_has_no_invented_duration test_m112 test_m106 test_runtime test_tasks.TaskTests.test_presets_cannot_publish_even_in_child_definitions test_tasks.TaskTests.test_local_preset_overrides_and_cli_params_apply_to_device_only
```

[兼容性变更](../contracts/control-v1.sql)只新增 `fleet_plans` 和 `fleet_jobs` 两张表。升级真实库前先停任务并保留一致性备份。回退时保留新库和计划清单，旧版可按原编号单独接续已有子任务，避免重复执行整批。M10 旧计划中未分派且未落盘的项目无法追溯恢复。

实际进程强退、多进程争用、旧库副本迁移和双系统全量回归留待后续测试阶段。

## M11.3　限量补采与本地重建

在同一工作目录执行 `python -m phoneflow repair RUN_ID --limit 5 --seconds 180 --comment-screens 2 --work-dir WORK_DIR`。默认使用模拟数据。仅按原平台和作品引用定向读取，不重跑搜索批次。实际设备仍需要显式指定原绑定，调用与单篇补采共用的定位逻辑。`--search-screens` 只控制定位失败后的一轮扩大搜索。`--limit 0` 仅生成本地结果。

- 无待补目标时不启动子任务。需要读取时生成一个独立的只读任务，继承原设备归属，保存首轮公开观察结果及定向读取进度。`stop` 和 `resume` 使用新编号。新任务可独立归档，额外空间随首轮采集量增长。原报告和原任务进度不变。
- `path` 指向合并结果，`gap_path` 指向本次缺口明细。Excel 增加补采记录页。`initial_comments` 和 `added` 统计首轮文字条数和去重净增。`gaps` 统计仍缺失的作品，`undetermined` 是其中引用不明、定位或读取失败等无法判断的作品数。超过数量上限单列。原批次中断或部分完成时保留原状态，避免掩盖未选到的作品。
- 导出被占用时只重试一次，仍失败保留补采编号和 `export_error`。之后执行 `python -m phoneflow export REPAIR_ID --work-dir WORK_DIR`，只在本机重建。重复导入带可靠编号的相同数据不会新增行。无可靠编号的评论沿用保留原始记录的策略。
- [定向测试](../tests/test_m113.py)覆盖零缺口、两平台共用编号、相同前缀、歧义、预算、重复导入、单平台失败、停止续跑、文件被占用和独立归档。回退时先导出合并结果，保留补采任务库，旧版仍能读取首轮报告。

## M11.4　跨平台组合与预算

新增[条件与循环预算](workflows.md)及[可运行示例](../examples/bounded-review.yaml)，共用 M11.3 的去重及补采统计。合成样本中两个平台各取五篇，首轮 8 条，定向补采净增 2 条。另测广告、直播、空列表、重复作品、单平台超时、提前停止和断点接续。旧版联合模板的八个步骤仍依次只调用一次。回退时改用原 [joint-review.yaml](../examples/joint-review.yaml)，保留新版快照和报表，旧运行器无法理解新增条件与动作。

## M11.5　统一摘要与常用入口

在项目根目录的虚拟环境中运行以下离线示例。命令行默认保持原有输出。追加 `--summary` 返回[有长度限制的摘要](../phoneflow/summary.py)。[仓库版 Skill](../skills/phoneflow-android/SKILL.md)和 Windows 快捷入口默认对这些操作使用同一摘要。只有需要本机明细时才加 `--details`。ESP32 按键沿用现有入口和协议。

```powershell
python -m phoneflow quick bounded_review --work-dir .local/demo --summary
python -m phoneflow status RUN_ID --work-dir .local/demo --details
python -m phoneflow fleet-status FLEET_ID --work-dir .local/fleet-demo --summary
python -m phoneflow.shortcut stats RUN_ID --work-dir .local/demo
```

- 多设备计划保留任务总量、完成、失败、待办和各状态计数，最多展示三项异常和三个报告路径。`other_issues` 是没展开的异常项数。历史、活动任务和最近计划最多展示五项，`omitted` 是本次查询结果中省略的项数。
- 中断可用 `resume_hint` 查看原目录续跑方法。存在结果未知的动作时不提供自动续跑建议。补采导出失败显示 `export_hint`，仅重出本地报表。任务参数、正文、设备别名、连接凭据和未识别的自由文本不进入摘要。本机报告路径可包含工作目录，完整明细仅供本机查看。
- [合成测试](../tests/test_m115.py)使用 UTF-8 紧凑 JSON，每隔一项设为失败，最后一项为中断。10 项原始输出 2,611 字节、摘要 578 字节。1,000 项原始输出 250,518 字节、摘要 590 字节。字节数受字段和实际路径长度影响，未测模型 Token 数。
- 回退时保留工作目录并改用默认命令行。更新 Skill 时脚本和项目命令行需要使用兼容版本。本次只测试仓库副本和临时安装，未覆盖已安装的 Skill 和系统快捷方式。

## M11.3 至 M11.5 定向复测

每组使用临时目录、合成样本和单个测试进程，连续跑两轮。各组包含交叉回归用例，计数存在重叠。

| 阶段 | 第一轮 | 第二轮 | 覆盖范围 |
| --- | ---: | ---: | --- |
| M11.3 | 25/25 | 25/25 | 补采、定位、去重、导表及归档 |
| M11.4 | 27/27 | 27/27 | 条件、共享预算、旧模板顺序、定向读取及运行器 |
| M11.5 | 18/18 | 18/18 | 摘要、入口一致性、临时目录、预设和动作契约 |

在 Windows 仓库根目录按阶段复现。另用临时安装跑了批次三入口对照、安装复用及模拟压测命令入口。完整离线回归后置。

```powershell
$env:PYTHONPATH = (Resolve-Path -LiteralPath tests).Path
python -B -m unittest test_m113 test_recollect test_quality test_archive test_m103.StorageTests.test_archive_one_completed_read_rebuilds_without_duplicates
python -B -m unittest test_m114 test_workflows test_m104.PlatformTests.test_registry_semantics_signatures_and_collections test_m113 test_runtime
python -B -m unittest test_m115 test_m111 test_batch.BatchTests.test_catalogue_and_all_presets_run_offline test_tasks.TaskTests.test_presets_cannot_publish_even_in_child_definitions test_m104.PlatformTests.test_registry_semantics_signatures_and_collections
```
