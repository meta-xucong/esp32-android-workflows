# M8 使用指南

多关键词持续负载、故障注入和逐行导表的复现命令见 [M9.7 只读压测](m97-stress.md)。

以下示例都在仓库根目录用项目虚拟环境运行，只用合成数据。`--work-dir` 指向同一个本地目录。设备和账号设置不参与导出。

## 从已有数据恢复

```powershell
$work = ".local/demo-m8"
$sample = python -m phoneflow quick cross_platform_review --work-dir $work | ConvertFrom-Json
python -m phoneflow history --limit 10 --work-dir $work
python -m phoneflow history --status interrupted --work-dir $work
python -m phoneflow history --gaps --work-dir $work
python -m phoneflow export $sample.run_id --work-dir $work
python -m phoneflow export $sample.run_id --format html --work-dir $work
```

- `history` 显示最近任务，按创建时间倒序排列，同一时间按写入顺序排列。`--limit` 在 1 到 200 之间。`--gaps` 包括中断、失败、部分完成、跳过和已知缺口。`saved_posts` 表示已完成的逐篇读取数量。
- `export RUN_ID` 只使用数据库里已保存的业务数据。支持 `auto`、`xlsx`、`json` 和 `html`。联合调研默认使用 Excel，小红书单独调研默认生成 JSON 和 HTML。纯导航或提交没有采集数据时返回 `NoObservations`。中断前没有保存的内容无法还原。
- 每次独立导出都放在 `outputs/<运行编号>/exports/<版本>/` 下。原表可以保持打开。目录写入遇到权限问题时换一个版本重试一次。输出中的 `source_status` 是原任务状态，`empty_sources` 列出未获得作品的来源。导出部分结果时应使用已有文件，退出码 2 不代表需要重跑。
- `resume RUN_ID` 用来继续未完成的采集，会沿用原模式和工作流。已跳过或结果未知的提交不会被重新执行。需要取回数据时用 `export`，不会启动手机动作、发起原任务或改变原进度。

## 故障隔离

上游没有输出时，只跳过依赖它的循环并记为 `missing_input`。合成或真实来源返回正常空列表时，计零条继续。缺少作品引用、缺少预期的结果字段时分别记录 `missing_ref` 和 `missing_output`。存储故障仍会使任务明确失败。诊断与测试只在开发时运行。

## 缺口清单与离线增量

如果需要回到已有搜索结果中补读某篇作品，可用 [M9 定向补采](m9-device-validation.md)。下面的 `gaps` 和 `export` 仅操作本地文件。

```powershell
python -m phoneflow gaps $sample.run_id --work-dir $work
python -m phoneflow export $sample.run_id --supplement examples/fixtures/supplement.json --work-dir $work
```

`gaps` 输出的 JSON 数组只含平台、作品引用和缺口原因。`not_read` 表示未读完，`author_id_unavailable` 表示未获得公开账号，`no_visible_text` 表示未取得文字。`gaps` 按作品计数，`gap_counts` 按原因计数。一篇可以同时有两种缺口。`zero_comments` 单列页面显示零评论的作品，`empty_sources` 表示没有选取到作品。`requested` 是请求上限，`posts_by_platform` 和 `by_platform` 分别为实取作品和评论数。任务状态与样本完整度分开统计。

参照[增量样例](../examples/fixtures/supplement.json)，在私人目录中准备补采内容。`--supplement` 可重复。按 `platform` 和 `ref` 匹配原作品，仅补空缺的公开账号 `author_ref`、评论总数 `comments_total` 及新增的 `comments`。已知评论按来源、作品、评论编号去重，无可靠编号的独立记录保留。重复提供完全相同的增量只应用一次。Excel、HTML 和 JSON 中可分辨补采记录。`added` 是新增数，`unmatched` 表示未找到原目标。合并只影响本次导出，下次需要增量时仍须指定文件。程序不会自动搜索手机。

## 多关键词和独立子任务

```powershell
python -m phoneflow batch --plan examples/batch.json --work-dir $work
python -m phoneflow batch --keyword 城市 --keyword 骑行 --platform xhs --posts 3 --work-dir $work
```

[批次样例](../examples/batch.json)按关键词顺序，再按平台顺序编号 `p01`、`p02` 等。省略 `--platform` 时默认抖音和小红书。`--keyword` 和 `--platform` 均可重复使用，保留首次出现顺序。命令行参数覆盖计划中的全局参数，`overrides` 局部配置优先。每个组合分别受篇数、搜索屏数、评论屏数限制。`--seconds` 约束本轮整批操作，受运行器总预算限制。恢复时重置本轮预算，使用保存的模板和参数。

用 `python -m phoneflow status --active --work-dir $work` 找到活动任务的编号和 `parts`。其中 `topic` 表示关键词在计划中的序号。下列命令用实际编号替换 `RUN_ID`，按需选一条执行。

```powershell
python -m phoneflow stop RUN_ID --part p02 --work-dir $work
python -m phoneflow resume RUN_ID --part p02 --work-dir $work
python -m phoneflow resume RUN_ID --work-dir $work
```

可以停止排队中或运行中的子任务，其余组合继续。原进程释放后，指定编号只接续该项，省略编号接续所有未完成项。已经跳过的失败项保留缺口。工作簿的「关键词命中」按每个任务记录原样本，涵盖空结果和未完成项。全局结果去重后保留所有关键词关联。`requested` 为各平台跨关键词的篇数上限之和。每次正常启动使用新运行编号。离线示例从不提交消息或评论，`mode=mock` 表示使用模拟动作。

## 一条摘要与按需明细

`batch` 和批次 `resume` 的命令行摘要中，`parts_completed` 是完成的子任务数，`part_count` 是总数。需要明细时才使用 `status RUN_ID`。仅选取作品的任务没有请求评论，不计入未读缺口。历史中的 `saved_posts` 按逐篇读取次数统计，同一篇可能命中多个关键词。`posts` 是跨关键词去重后的作品数。

```powershell
python -m phoneflow stats --work-dir $work
python -m phoneflow stats $sample.run_id --work-dir $work
python -m phoneflow export --latest --work-dir $work
python -m phoneflow gaps --latest --work-dir $work
```

`stats` 省略编号时选最近创建的任务。`--latest` 选最近具有已完成的作品读取、评论读取或调研合并步骤的任务，跳过单纯导航和消息提交。可能匹配模拟任务，指定来源时应传编号。Windows [快捷方式 10 至 14](entrypoints.md) 与安装后的 [Skill](../skills/phoneflow-android/SKILL.md) 共用同一套本地命令。

统计随每轮结束一次落库，累计已保存的启动和续跑。`invocations` 是已记账的轮数，包含正常收尾的中断。老任务或尚未结束的首轮可能为零，此时不推算耗时。`elapsed_ms` 累加各轮耗时，不包含轮次间的等待。`retries` 统计动作第二次尝试，`reconnects` 统计重连尝试。`device_calls` 和 `host_calls` 分别统计设备命令与电脑端恢复命令。`layout_reads`、`screenshots` 统计界面读取、截图请求。无需增加设备命令或模型调用。这些计数不能直接换算为模型费用。
