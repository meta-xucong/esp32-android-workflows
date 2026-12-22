# M16 跨应用工作流与任务模板

[蓝图](m13-m18-blueprint.md) · [控制台](m17/usage.md) · [联合工作流](../examples/weekly-feedback.yaml) · [多设备计划](../examples/weekly-split.json) · [动作契约](../contracts/actions.json)

## 先运行一次周报

在控制台首页选择“看看大家怎么评价”，保持默认主题“城市骑行”。需要文字版时展开“更多设置”，勾选“同时把文字草稿保存在电脑上”。点“开始试用”，完成后点“查看这 3 条原话”，可追溯作品、评论者、回复关系与命中词。点“保存全部结果为表格”会保存新副本。

在已激活项目虚拟环境的终端，以下命令将合成样本和运行记录保存在独立工作区。

```powershell
$work = ".local/m16-demo"
$run = python -m phoneflow quick weekly_feedback --param "keyword=城市骑行" --param posts=2 --param draft=1 --work-dir $work --summary | ConvertFrom-Json
$run | Select-Object run_id, weekly_state, comments, clue_count, path, draft_path
python -m phoneflow status $run.run_id --work-dir $work --summary
python -m phoneflow export $run.run_id --format feedback --work-dir $work --summary
python -m phoneflow export $run.run_id --format draft --work-dir $work --summary
```

**周报按需生成，统计范围是本次任务的可见样本。** 当前不定时运行，也不按自然周筛选发布时间。电脑用[本地词表规则](m14-feedback.md)初筛，线索包括疑似负面和褒贬并存。主题可以重叠，评论总数和线索数按去重后的评论计算。结果需结合原文复阅。

| 参数 | 默认值 | 含义 |
| --- | --- | --- |
| `keyword` | 城市骑行 | 本次两个平台使用同一关键词 |
| `posts` / `screens` | 2 / 2 | 每平台作品上限和搜索屏数 |
| `comment_screens` / `threads` | 1 / 2 | 每篇首轮评论屏数和最多展开的讨论串数 |
| `seconds` | 180 | 单次运行的总采集秒数，仍受执行器或设备配置中更短的时限约束 |
| `repair_limit` / `extra_screens` | 1 / 3 | 每平台最多补采几篇、每篇补采读取的屏数。上限为 0 时关闭补采 |
| `reserve_s` | 15 | 每个平台开始补采时至少要剩余的秒数 |
| `draft` | 0 | 改成 1 时同时写 `weekly.txt`。也可在任务结束后单独导出 |

同一设备先采小红书，再采抖音。汇合后，按可见点赞数从有缺口的作品中选出补采对象，按原作品引用再读取一轮。剩余时间不足时保留缺口。两个平台的相同作品编号和评论编号可以并存。

## M16.1 传递和筛选结果

引用写成完整的字段路径，例如 `$initial.rows`、`$pick.items.0.likes`、`$report.path`。数组从 0 起算。只读取 JSON 字段和数组元素，读到的文本按原样保留。普通动作缺少上游字段时只跳过该依赖，允许部分结果的汇总动作可以接收空值。

以下片段可放在 `data.research` 生成 `initial` 后。它先筛出含“售后”的评论，按平台统计条数和点赞数，再取点赞最多的五条供后续步骤使用。

```yaml
- id: pick
  action: data.select
  args:
    source: "$initial.rows"
    where:
      - { field: text, op: contains, value: 售后 }
    sort_by: likes
    order: desc
    group_by: platform
    sum_by: likes
    fields: [text, likes]
    limit: 5
```

- `count`、`sum`、`groups` 在截取前统计。每组提供 `key`、`count`、`sum` 和循环可用的 `ref`。缺少分组键的记录不单独成组，缺失或非数值的求和字段跳过。
- `items` 和 `selected` 分别是截取后的记录及条数。排序支持 `asc` 和 `desc`，缺失值排末尾。同值保持原顺序。选字段后仍保留平台、作品、评论和来源等已有引用。
- 跨平台逐条处理时可配合 `foreach: "$pick.items"` 和 `key_fields: [platform, post_ref, id]` 生成断点键。省略 `key_fields` 时沿用单个 `ref`。
- 原文保存在本机任务库和导出文件。`--summary` 只返回有限的统计、路径和异常信息。

## M16.2 根据结果和剩余预算分支

```yaml
when:
  all:
    - { field: "$pick.count", op: gt, value: 0 }
    - { field: "$initial.coverage.xhs.gaps", op: gt, value: 0 }
  any:
    - { field: "$budget.items", op: exists, value: false }
    - { field: "$budget.items", op: gte, value: 1 }
  min_seconds: "$params.reserve_s"
```

`all` 需要组内全部满足，`any` 需要至少满足一项。不同条件组之间取交集。可同时使用 `empty`、`nonempty` 和 `min_seconds`。比较和筛选支持 `eq`、`ne`、`gt`、`gte`、`lt`、`lte`、`contains`、`in`、`exists`。缺失字段只满足 `exists: false` 对应的判断，显式 `null` 仍算字段存在。字符串包含匹配忽略大小写。

根流程可写 `budget: { seconds: "$params.seconds", items: "$params.cap" }`。比较条件中的 `$budget.seconds` 是当前剩余秒数，`$budget.items` 是未分配的循环额度，不设条数上限时该字段缺失。每次进入分支都重新读取剩余量。循环还可用 `max_items` 单独限量。

`data.research` 启用 `coverage: true` 后，`coverage.<平台>` 下提供 `selected`、`read`、`comments`、`gaps` 和 `state`。`data.supplement` 传入这份覆盖记录后重新计算，保留各来源的差异。

| 来源状态 | 解释 |
| --- | --- |
| `sampled` / `partial` | 已采到文字，后者仍有作品缺口 |
| `empty` | 搜索成功，未选到作品 |
| `zero` / `unread` | 页面显示零评论，或选到作品但没有可分析的文字 |
| `unavailable` / `interrupted` | 来源读取失败，或采集被中断 |

## M16.3 保存、复制和拆分

控制台与命令行在同一工作区共用 `.local/console-templates.json`。示例工作区单独存放。模板保留预设名和参数，不携带设备、原始聊天内容或发布权限。以下命令沿用上面的 `$work`。

```powershell
$saved = python -m phoneflow template save --title 通勤周报 --preset weekly_feedback --param posts=2 --work-dir $work | ConvertFrom-Json
$id = $saved.template.id
python -m phoneflow template list --work-dir $work
python -m phoneflow template show --id $id --work-dir $work
python -m phoneflow template copy --id $id --title 徒步周报 --param "keyword=周末徒步" --work-dir $work
python -m phoneflow template edit --id $id --param threads=3 --work-dir $work
python -m phoneflow template run --id $id --param draft=1 --work-dir $work --summary
python -m phoneflow fleet examples/weekly-split.json --work-dir $work --summary
```

`run` 的覆盖参数只影响本次执行。多设备计划在 `jobs` 与 `split` 中选一种。使用[示例计划](../examples/weekly-split.json)时，`split.preset` 可换成 `split.template_id` 并填入同一工作区的模板编号。只支持多设备入口开放且带关键词的只读预设。`split.params` 可覆盖模板参数。

- `keywords` 会去掉首尾空白和重复词。`distribute` 按设备声明顺序轮流分配，每个词执行一次。`all` 在每台设备执行全部关键词。
- 示例中三项任务依次分配给 `demo-a`、`demo-b`、`demo-a`，各自生成工作簿。省略真实设备开关时不会连接设备。
- 启动计划时保存步骤和参数快照。修改、复制或删除模板不会改变已排队和待续跑的任务。多设备计划用 `python -m phoneflow fleet-resume FLEET_ID --work-dir $work --summary` 继续。

## M16.4 周报、草稿和恢复

Excel 的八张表分别为反馈周报、采集概览、作品明细、评论原文、负面线索、主题汇总、采集缺口和补采记录。`weekly_state` 为 `clues` 时显示线索，`coverage` 表示样本没有命中，`insufficient` 表示没有可分析的文字。个别来源失败时仍导出其余来源，按 `source_states` 查看各自状态。

`report.draft` 只在电脑上写出文字摘要。生成草稿不会打开微信、选接收人、发布或调用 AI。重新导出时可在 `feedback` 或 `draft` 格式下用 `--rules` 指向本机词表，原文件保留。

主动停止后可以按原任务编号导出已保存的读取结果。采集预算耗尽时，流程尽量先生成阶段报告。用 `python -m phoneflow resume RUN_ID --work-dir $work --summary` 续跑，已完成的搜索和作品读取继续复用。数据变化后重新汇总，保留先前文件。流程中的已提交、结果未知动作均不会重放。

## 本轮验证范围

使用[合成数据](../examples/fixtures/weekly-feedback.json)。城市骑行首轮 5 条，定向补采新增 1 条，最终 4 篇作品、6 条文字和 3 条线索。周末徒步输出覆盖范围，未收录的主题输出数据不足。另覆盖单个来源失败、预算不足、手动停止、恢复、模板修改后续跑和两台模拟设备分配。

```powershell
$env:PYTHONPATH = "tests"
python -B -m unittest test_m161 test_m162 test_m163 test_m164
python -B tools/check_materials.py
```

控制台已用示例工作区实测启动、查看线索和再次导出文字。M16 尚未验证真机跨应用前台切换、补采原作品的定位率和多台真机并行。离线样本结果不能推算真机成功率。
