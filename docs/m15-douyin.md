# M15 抖音浏览与双平台评价分析

## 使用入口

[电脑控制台](m17/usage.md)的“更多任务”中可选“按兴趣浏览抖音”“查看抖音博主的作品”“看抖音评价”或“对比两个平台的评价”。桌面模板可以保存关键词和预算。命令行与本机 [PhoneFlow Skill](../skills/phoneflow-android/SKILL.md) 共用这些预设。下面是离线演示，使用[合成样本](../examples/fixtures/douyin-feedback.json)。用户明确要求操作已配置的真机时，在对应命令末尾加 `--configured`。

| 操作 | 预设 | 结果 |
| --- | --- | --- |
| 按兴趣浏览推荐流 | [douyin_interests](../examples/douyin-interests.yaml) | 分开统计浏览、命中、略过、采集和有可见文字的作品 |
| 指定博主的公开作品清单 | [douyin_creator](../examples/douyin-creator.yaml) | 作品引用、博主公开账号、页面位置、排序依据、置顶标记和缺口 |
| 抖音评价分析 | [douyin_feedback](../examples/douyin-feedback.yaml) | 按作品汇总主评论、回复、可见昵称与本地词表分析 |
| 双平台评价分析 | [cross_platform_feedback](../examples/joint-feedback.yaml) | 跨平台筛选、去重、六页工作簿，保留各自来源 |

```powershell
python -m phoneflow quick douyin_interests --param "include=城市骑行,单车" --param "exclude=广告,带货" --param count=20 --param seconds=300 --param hit_ms=4500 --param miss_ms=500 --param collect_limit=3 --summary
python -m phoneflow quick douyin_creator --param "creator=演示骑手" --param sort=likes --param posts=2 --summary
python -m phoneflow quick douyin_feedback --param "keyword=城市骑行" --param posts=2 --param comment_screens=2 --param threads=2 --summary
python -m phoneflow quick cross_platform_feedback --param "keyword=城市骑行" --param posts=2 --param threads=2 --summary
python -m phoneflow export RUN_ID --format feedback --summary
```

### M15.1 兴趣浏览

- `include` 和 `exclude` 按逗号、中文逗号、顿号或换行拆分，不区分英文大小写。命中任一排除词即略过。兴趣词留空匹配所有能读取标题的作品。只按条数浏览时也可以用原来的 `douyin_feed`，留空匹配词就不读标题。
- `count` 与 `seconds` 先到的上限生效，单项填 0 可关闭该项。仍受设备的 `browse_limit` 及整次任务 `run_timeout_s` 限制。5 分钟是请求上限，设备配置为 180 秒时会更早结束。打开推荐页、读取标题、翻页和展开评论都使用真机时间预算。离线只按停留时间模拟。
- `hit_ms`、`miss_ms` 表示识别标题后的额外停留时间。为读取界面树，程序会尝试暂停视频。停留时间不等同于有效播放时长。
- `collect_limit` 限定前几条不同的命中作品，默认 3，填 0 时只浏览。作品即使重复出现也只采一次。遇到读不到的评论面板时，保留作品并记录缺口，不挪用后续作品替代。额满后继续浏览。`comment_screens` 控制每篇读取的屏数，`threads` 控制每篇最多展开多少条讨论串。
- `visited` 统计浏览位置，`matched` 统计命中位置，`passed` 为其余位置，其中 `excluded` 表示明确排除。`posts` 是去重后选取的作品数，`collected` 是完成评论抽样的作品数，`with_comments` 统计实际有文字的作品。未请求采集的作品不会计成读取缺口。推荐页可能只有昵称，公开抖音号留空。推荐流位置不能用来补采或执行互动。

### M15.2 博主作品

填入 `creator` 完整昵称，可加 `account` 指定公开抖音号。在“用户”分类找精确名称，最多查六屏。有些客户端只在画面中绘制昵称。遇到昵称列不可读时，在 Windows 本机对该区域做一次 OCR，图像只驻留内存。同屏重名、无匹配、公开账号读不到或与请求不符时结束此分支。

按 `screens` 浏览主页，按 `posts` 取作品。`sort=visible` 保留页面出现顺序，`sort=likes` 在实际浏览的屏数之内按可见点赞数排序。遇到只展示封面和热度的格子，按需进入作品读取标题。未知数值排在已知值后面。置顶保留标记，相同作者与可见标题只计一次。抖音没有提供稳定作品号时，同一作者的同标题作品可能被归为一项。`shortfall` 表示未能取齐的数量，缺口原因在摘要及“采集概览”中。

### M15.3 评论和回复

两个平台在同一设备上依次操作，`posts` 和 `screens` 分别作用于各平台。普通 `douyin_review` 沿用原采集模式。新评价预设显式传入 `threads`，可设 0 至 12。只操作“展开回复”专用行，0 表示仅读取当前可见内容。根评论、楼中楼及评论者属于同一个作品引用。未看到父评论或回复对象不唯一时，对应引用留空。评论者公开账号仅采页面明确展示的值，不访问评论者主页。

两边沿用 [M14 字段与词表](m14-feedback.md)。作品和评论按平台、作品引用及评论引用分开归档，跨平台同编号也会保留。在“评论原文”页同时按平台、作品、倾向与关键词筛选。Excel 含采集概览、作品明细、评论原文、负面线索、主题汇总和采集缺口。重导在本地用当前词表重新计算，原始结果保留。词表只筛出值得复阅的线索，不接入 AI。

## 单项互动

M15.4 的入口只在 [独立请求](publishing.md) 中使用。先取得用户对这一项具体操作的授权。浏览、采集、报表、控制台、ESP32 和本机 Skill 均不会自动发起互动。

| 单步工作流 | 授权动作 | 参数 |
| --- | --- | --- |
| [准备评论](../examples/publish/douyin-prepare-comment.yaml) | `douyin.prepare_comment` | `target`、`text` |
| [准备回复](../examples/publish/douyin-prepare-reply.yaml) | `douyin.prepare_reply` | `target`、`comment_ref`、`text` |
| [点赞](../examples/publish/douyin-like.yaml) | `douyin.like` | `target` |
| [收藏](../examples/publish/douyin-favorite.yaml) | `douyin.favorite` | `target` |

本地函数 `phoneflow.adapters.douyin_interactions.address(work_dir, run_id, post_ref, comment_id=None)` 从一份已保存报告提取 `target` 和可选的 `comment_ref`。输入工作目录的 `Path`、任务编号、抖音作品引用和可选的评论引用。它只返回定位参数，不生成授权或触发手机动作。正文另填入指定的草稿请求。目标、动作、正文及设备作用域必须属于同一请求。

重新定位时，搜索结果使用原搜索词、作者、标题和作品引用，主页清单使用公开账号、作者和作品引用。回复定位按原作品、评论编号、原文和明确的回复按钮进行，必要时只展开原讨论串。页面位置变化过大或目标不明时跳过。准备草稿只写编辑框，结果记为 `drafted`，是否保留草稿由应用决定。点赞和收藏只在唯一、明确未选中的控件上执行一次。已选中时不会取消，超时结果未知时不会重放。实际对外提交仍受[单次请求规则](publishing.md)约束。

## 本轮验证范围

| 场景 | 结果 |
| --- | --- |
| 推荐流真机短测 | 两条均未命中时未采评论。另一次留空兴趣词，两条都命中，只采第一条的 3 条文字。该作品在推荐页未显示公开抖音号，保留缺口 |
| 公开博主主页 | 本机 OCR 读取昵称后，按页面顺序和点赞数分别取到 2 条。公开账号符合原目标，热度样本降序且不重复 |
| 自然风光公开作品 | 读取两屏、最多展开 2 个讨论串，得到 12 条文字，其中 6 条为带上级引用的回复。人工未逐条核对语义 |
| 双平台联合分析 | 合成样本取得 3 篇、5 条评论，跨平台同编号保留。浏览器中按抖音与负面线索组合筛选得到 2 条 |
| 互动路径 | 仅离线模拟草稿、点赞、收藏、定位失败、超时与防重复。没有在真机输入草稿或执行互动 |

这里只记录小样本。跨平台连续真机运行、长时间浏览和真实互动尚未验收。真机数据只保留在本机忽略目录。后续按[蓝图](m13-m18-blueprint.md)推进 M16 结果传递和跨应用编排。
