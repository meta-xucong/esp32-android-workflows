# M4 抖音与跨平台采集

[真机配置](device.md) 沿用原设备别名和本地设置。新增依赖 openpyxl，在仓库根目录运行 `python -m pip install -r requirements.txt`。以下 `python` 指向虚拟环境。命令只对获授权的手机执行，不点赞、不收藏、不关注、不发言。

## M10 作品引用

两平台搜索卡片的本地引用以 `v2-` 开头，使用平台、可见作者和完整可见标题。旧引用保留在 `legacy_ref` 中。引用只适用于应用展示的信息，不能当作平台永久编号。同屏重复卡片会从候选中排除，旧目标须唯一且作者和完整标题一致。补采纠偏仍最多一次，不按排名替代。旧增量合入新样本时，仅在一对一对应的情况下接受。保留同一作品内的新旧评论引用别名用于去重。

标题被截断、不同作品显示完全相同的作者与标题、同一用户重复同文评论时仍可能无法区分。可通过任务统计查看 `ambiguous_cards`、`ambiguous_targets`、`first_hits`、`retry_hits`，未发生的计数默认为 0。这些计数来自采集本身读取的页面，不另行读屏。

## 四种入口

| 任务 | 示例与行为 |
| --- | --- |
| 限量刷抖音 | [推荐流](../examples/douyin-browse.yaml) 默认浏览 5 条，不读取界面。`count` 与 `seconds` 先到的上限生效，秒数为 0 时只按条数。`dwell_ms` 是目标停留毫秒数。 |
| 获取抖音评论 | [单平台调研](../examples/douyin-review.yaml) 搜索视频，按可见点赞数选择热门候选，在一次访问中采集公开博主信息和评论。 |
| 对相同关键词做联合调研 | [双平台调研](../examples/joint-review.yaml) 依次执行抖音和小红书子流程，去重，输出工作簿。默认每个平台 3 屏、最多 2 篇、每篇最多 2 屏评论。 |
| 只对推荐流命中项采集 | [浏览与搜索组合](../examples/review.yaml) 对抖音逐条按标题筛选，再在小红书搜索。两边允许空结果，最终导出 JSON。 |

```powershell
python -m phoneflow run examples/douyin-browse.yaml --device lab --param count=5 --param seconds=15
python -m phoneflow run examples/douyin-browse.yaml --device lab --param count=3 --param match=骑行
python -m phoneflow run examples/douyin-review.yaml --device lab --param keyword=城市骑行
python -m phoneflow run examples/joint-review.yaml --device lab --param keyword=城市骑行 --param posts=2 --param screens=3 --param comment_screens=2
python -m phoneflow resume RUN_ID --device lab
```

移除 `--device lab` 即可在合成样例上运行，不访问 ADB。示例关键词和阅读上限用于演示，不承诺动态结果和命中数。多个任务不要同时操作同一手机。运行时只输出一行 JSON，按 Ctrl+C 可中断。

## 浏览与提取

- 纯浏览直接进入推荐流。第一个位置算一条，其后每次上滑加一。`visited` 表示执行的浏览位置数，不保证每条都播放完毕或内容不同。纯浏览不会为每一条读取屏幕，因而 `rows` 为 0。时限从打开推荐流后的停留开始，已启动的命令与内容读取仍受批次预算约束。
- 指定 `match` 才提取标题并做不区分大小写的包含匹配。动态播放可能让 Android 等待界面静止超时，推荐流使用系统媒体暂停键，避免点击直播预览。读不到标题或无法打开所需评论面板的次数列在 `unread`，此时运行结果标为 `partial`。读取失败最多再尝试一次，不从头重复整批手势。
- 刷推荐流后视频可能重新排序。需要读取命中项评论时用 `douyin.browse` 的 `comment_screens` 参数在当前作品内采集，`douyin.comments` 复用已保存的内容。需要指定主题的稳定样本时，使用搜索流程。
- `apps.douyin.browse_limit` 限制单次推荐流数量。配置模板里的 `pause_point` 和 `swipe` 仅为示例，可按手机竖屏布局在本机调整。搜索页按当前可见卡片取标题和作者，评论入口只使用有明确评论标记的控件。页面改版、广告、直播、无文字评论和折叠回复会影响覆盖率。

### Windows 可选的标题识别

在安装简体中文 OCR 的 Windows 电脑上，可以在虚拟环境运行 `python -m pip install -r requirements-windows-ocr.txt`。在调研任务中，它只用于指定 `match` 的推荐流。Android 读取超时或没有返回可用的界面树时，程序在抖音仍是前台的情况下取一帧到内存，仅识别左下方的标题区域。图片不写入磁盘，不发送到云端。设置本地 `apps.douyin.ocr_on_error = false` 可关闭这一功能。

识别出的作品标记为 `source=ocr`。该结果只供标题筛选，不能据此推测按钮位置、账号或评论数。没有可靠的标题或评论入口就标为未读，跳过并保留已有结果。单个推荐位置可能是直播或广告。纯浏览和常规搜索均不使用截图识别。

## 合并与 Excel

`data.research` 接收每个平台的作品列表与已读数据。按平台、作品引用和评论引用去重。缺失引用的独立评论保留。同名博主与相同文案可能发生误合并。本地引用只用于本次采集关联。`report.xlsx` 也可以直接接收 `data.merge` 产生的 `rows`。

| 工作表 | 读法 |
| --- | --- |
| 采集概览 | 比较已选作品、有文字的作品和实际采集条数。缺失平台以零条保留。 |
| 作品明细 | 按平台筛选标题、博主、公开账号、作品点赞数、页面评论数、采集条数、采集情况和作品引用。 |
| 评论原文 | 按平台及作品引用回查每条文字。空白的获赞数表示未能从页面取得。正文按普通文字写入。 |

`path` 为本机 `outputs/<运行编号>/review.xlsx`。摘要中 `rows` 是去重后评论总数，`by_platform` 是各平台评论数，`posts` 是入选作品数。`gaps` 统计未完成读取或没有读到预期文字的作品。未展示的作者号码留空。不能根据一批抽样推断所有用户的观点。表中不含自动情感标签。

## 组合、恢复与故障

[抖音子流程](../examples/flows/douyin.yaml) 与 [小红书子流程](../examples/flows/xhs.yaml) 分别导出 `items` 和 `notes`。同一份子流程可以多次调用，参数和断点按调用路径独立。两个平台读取能力各自注册，沿用同一套设备排队、次数限制和进度存储。

单篇找不到时只纠偏一次，随后跳过，其他作品照常处理。独立来源失败时另一平台可继续。整机离线或超过本次运行时限时尽量导出已采集部分，恢复时重新生成表格。增加采样数时，可根据本机耗时调整 `execution.run_timeout_s`。默认 180 秒在较大批次或网络缓慢时可能不够。

开发回归使用 `python -m unittest discover -s tests`。其中 [子流程测试](../tests/test_workflows.py) 覆盖中断、多次调用和快照恢复，[抖音测试](../tests/test_douyin.py) 检查手势数量和模拟页面，[工作簿测试](../tests/test_research.py) 回读 Excel 并核对跨平台去重、前导零、公式文本与部分结果。所有回归都使用合成数据。
