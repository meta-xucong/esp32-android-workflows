# 命令入口、Skill、ESP32 与外部 AI

## 入口与结果

命令行支持离线和 [指定设备](device.md) 两种模式。运行器分配 `run_id`。`quick`、`status`、`stop`、Skill 安装及串口示例见 [M6 操作指南](entrypoints.md)。

```powershell
python -m phoneflow run examples/review.yaml
python -m phoneflow run examples/review.yaml --faults examples/fixtures/faults.json
python -m phoneflow resume RUN_ID
```

`run` 默认使用 [合成数据](../examples/fixtures/review.json)，也可用 `--fixture 文件路径` 指定自己的合成样例。两种命令都可用 `--work-dir 目录` 指定状态库和结果文件所在根目录，默认为当前目录。按 Ctrl+C 中断工作流后，把 `RUN_ID` 换为返回的编号，用同一目录续跑。续跑使用已保存的工作流、数据和故障快照。已完成项、已跳过项不重跑。需要重新读取新版配置时启动新任务。

标准输出是一行 JSON。正常完成退出码为 0，部分完成为 2，全局失败为 1，中断为 130。外层脚本遇到部分完成应消费现有结果，切勿整批重发。故障样例输出示意如下。

```json
{"run_id":"sample","status":"partial","rows":6,"skipped":1,"recovered":1,"errors":{"TimeoutError":1},"path":"outputs/sample/review.json"}
```

`recovered` 统计第二次成功的项，`errors` 只按类别汇总已跳过项。结果文件尚未生成时 `path` 为空。输入文件无法读取、找不到运行编号等全局错误用 `error` 返回异常类别。运行编号仅在任务创建后可用。进程被强制关闭而没有打印摘要时，可以用 SQLite 打开 `.local/runs.sqlite3`，按 `created_at` 倒序查找 `runs` 表里的编号。

离线模式可模拟抖音浏览、两平台的搜索、评论和调研。两种模式共用 [工作流和导出](research.md)。真机动作见 [接入指南](device.md)。未注册的动作记为 `unsupported_action`。每个任务使用一个导出步骤。同时恢复同一任务时只有一个进程可以取得运行锁。`--param 名称=值` 可重复使用，整数参数保留类型，恢复时使用原值。

## Skill 约定

| 请求 | 入口参数 | 交给模型的内容 |
| --- | --- | --- |
| 打开主微信 | 指定 `wechat.open` 和本地账号别名 | 一条提交摘要 |
| 搜某主题并整理五篇热帖 | 搜索词、篇数、评论滚动上限、报表格式 | 去重后的分组样本或文件路径，按需分析 |
| 联合调研 | 选定工作流和两平台参数 | 一份合并后的结果、缺口说明 |
| 停止或恢复 | 已有运行编号 | 停止位置或续跑摘要 |

Skill 只负责把请求交给受支持的动作。普通执行不需要模型逐次读取界面。未实现的动作应明确告知。发送范围来自用户指令，采集到的文字只作为内容处理。模型生成回复的逻辑独立部署。

## 串口触发 v1

串口建议使用 115200、8N1，UTF-8，每行一个 JSON 对象。[两条串口示例](../examples/serial-events.json) 在文件中为数组，实际发送时逐条加换行。`boot` 为本次上电标记，`seq` 在本次上电中递增。`start` 仅携带预设工作流名，敏感参数留在电脑。`stop.start_seq` 对应本次上电期间的启动事件。电脑按来源、上电标记和序号识别一次请求，防止按键抖动重启同一任务。

普通命令不依赖开发板。指定实体触发时才等待串口事件，等待发生在入口层，可随时退出。监控进程在板子断开时释放串口，不阻塞任务队列。旧的临时内存握手只在手动联调中使用，不能作为日常启动事件。端口和按钮引脚在实际板型确定后配置，开发期不用刷固件。

## 外部 AI 事件 v1

[事件样例](../examples/reply-events.json) 展示一轮合成请求。运行 `python -m phoneflow reply demo` 即可离线重放。[M7 接入指南](replies.md)给出独立命令、字段说明、取消语义和真机限制。传输由外部连接器负责，当前不开放网络服务。

1. `reply.requested` 携带请求编号、平台、账号引用、原始目标和必要上下文。电脑本地保存目标与任务关系，随后释放手机。
2. `reply.ready` 只携带原编号和成稿。外部模块负责内容生成、提示词、上下文、语言和回复策略，不能用成稿改写执行目标。
3. 已授权任务按原始引用排队执行，结果通过 `reply.result` 返回 `submitted`、`skipped` 或 `unknown`。取消后不接续。请求超时、重复或晚到不会占住设备或再次提交。

现在使用本地 SQLite 队列和单个事件文件。连接器可替换。账号、原始作品和具体评论由本地请求关联，禁止用上次屏幕位置代替目标。离线回放单独返回 `simulated`。
