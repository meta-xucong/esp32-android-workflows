# M8 使用指南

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

```powershell
python -m phoneflow gaps $sample.run_id --work-dir $work
python -m phoneflow export $sample.run_id --supplement examples/fixtures/supplement.json --work-dir $work
```

`gaps` 输出的 JSON 数组只含平台、作品引用和缺口原因。`not_read` 表示未读完，`author_id_unavailable` 表示未获得公开账号，`no_visible_text` 表示未取得文字。`gaps` 按作品计数，`gap_counts` 按原因计数。一篇可以同时有两种缺口。`zero_comments` 单列页面显示零评论的作品，`empty_sources` 表示没有选取到作品。`requested` 是请求上限，`posts_by_platform` 和 `by_platform` 分别为实取作品和评论数。任务状态与样本完整度分开统计。

参照[增量样例](../examples/fixtures/supplement.json)，在私人目录中准备补采内容。`--supplement` 可重复。按 `platform` 和 `ref` 匹配原作品，仅补空缺的公开账号 `author_ref`、评论总数 `comments_total` 及新增的 `comments`。已知评论按来源、作品、评论编号去重，无可靠编号的独立记录保留。重复提供完全相同的增量只应用一次。Excel、HTML 和 JSON 中可分辨补采记录。`added` 是新增数，`unmatched` 表示未找到原目标。合并只影响本次导出，下次需要增量时仍须指定文件。程序不会自动搜索手机。
