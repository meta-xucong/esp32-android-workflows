# 07 接口和数据契约（拟实施）
本文件规定最低必要改动；接口沿用本机控制台 /api/ 单层路径、GET/POST、X-PhoneFlow: console、JSON、现有标准错误返回；不新增公网服务、认证体系或模型代理。复用 profiles/knowledge/model 既有 API，缺设备绑定 UI 操作才增加一个入口。下列示例为合成数据。

## 1. 当前设备绑定
GET /api/ai-settings?device=lab
```json
{"device":"lab","label":"中兴","binding":{"state":"ready","profile_name":"小满","knowledge_scope":"默认业务","revision":1},"profiles":[{"name":"小满","revision":3},{"name":"商务","revision":1}],"scopes":["默认业务","产品售后"],"model":{"ready":true,"provider":"harness","model":"Dot"}}
```
state=ready/unconfigured/invalid。无配置不等于默认绑定；显式通用默认为 ready 且 profile_name:null。响应不包含设备连接密钥、原始物理标识、模型密钥或完整会话。现有 GET /api/phones、/api/config 的 reply_profile 字段继续返回实际绑定或 null；可加 binding_state，不隐式准备发送。只读使用现有离线约定；新设备配置变更按当前控制台连接/设备验证规则。

POST /api/ai-settings
```json
{"op":"bind","device":"lab","expected_revision":1,"profile_name":"小满","knowledge_scope":"默认业务"}
```
服务器从已配置稳定身份映射 alias，参数不可直接传 device_id，也不接受 platform/account/contact 选择器。首次 expected_revision=0（无行）；更新返回最新 binding。仅实际字段变化时 revision+1；同内容重复保存不变。null scope=不检索；空字符串、未知人设/范围、非法身份、版本不符、已有并发配置冲突返回既有错误语义，不修改旧值。所有 devices API 更新视图读取同一来源。

人设编辑复用 records.preferences 的 profiles/remember/save-profile/delete-profile（保留 revision），由 console 新设置入口必要时委托现有 API，若用户选择复制以新名称创建再绑定：保存新 profile 与绑定使用同一 assistant.sqlite3 事务或保留可恢复的新配置，绑定失败不能显示已切换。删除冲突时显示被绑定设备名称列表。global default 只用于新建建议/明确迁移；现有设备不跟随默认切换。模型配置沿现有入口。

## 2. 知识库接口
继续 GET/POST /api/knowledge；新增只读 op=scopes 返回独立 scope 名称（从原 documents DISTINCT 查询，包含有资料的范围；若当前空，可先建立/导入资料后选范围，允许无 scope）。原 stage/confirm/withdraw、文档版本保持。stage 可选 public_allowed:bool，默认 false；公开标志变更创建新文档版本并重新确认，不覆盖旧文档或伪造历史版本。仅明确整个文档可供公开回复才允许 true。UI 将开关收进文档高级设置。旧 CLI/对外历史说明仍支持不带 public_allowed，默认私用。来源内容为空或范围找不到时使用既有错误规范。

内部 lookup_facts(work, scope, question, audience="private"|"public")；普通用户在业务资料管理手动检索仍可看到自己的已确认私用资料（无外发），模型检索使用绑定 scope 和当前 audience，不能把管理 API 当作模型可自由调用工具。无 scope 时不访问资料；public 标记判断在本地查询及引用校验实施。避免将私用正文混入公开候选 prompt。已有 references_valid(work,refs) 扩展兼容 audience 参数/引用字段，未带 audience 的旧引用只在原授权历史读取及适用原任务时兼容，不能视为可公开。

## 3. 内部数据例
```json
{"platform":"douyin","scenario":"private_reply","audience":"private","messages":[{"speaker":"customer","type":"text","text":"这个多少钱"}],"coverage":"visible_only","current_turn_start":0,"history_gap":false}
```
context 内其他归属信息由执行者已持有的 verified target 填充，模型无权指定。向模型输出的请求含场景、实际媒体证据、授权范围内的必要文字、人设可用字段和共通提示；不含 binding revision 等本机控制信息或私用密钥。已有模型 schema 可接受：
```json
{"number":1,"facts":["A款单价"]}
```
由本地取数据（最多5个），再次生成：
```json
{"number":1,"text":"A款目前是每件 80 元","reply_kind":"grounded","auto_eligible":true}
```
本地附实际 reference（示意 scope + audience + question + 已有结构化 facts）并保留原消息/任务 revision；auto_eligible 只是语义建议，已有执行规则仍生效。若当前上下文并未指定 A 款，不应由模型猜 A 款；先问“你说的是哪一款”，示例中的事实查询仅在上下文明确款式时成立。

## 4. 错误、版本和调用约束
统一向现有 UI 返回中文短消息和 existing stale/validation 错误，不硬造多个新状态。分别落在“人设未配置”“此设备资料范围待设置”“设置已变化”“已保留原稿”“资料需核对”“AI 暂不可用”。对运行中任务仍沿原待办结果状态和许可。API 不自动发送、不打开应用、不启动计划。旧绑定快照缺失的纯历史必须可以看，旧任务想继续则进入原核实/新配置流程。模型请求的 scope/audience 适配和外发计划不创建额外的公网 endpoint。

## 5. 接口验收
直接 GET/POST 测未配置、新/旧版本、空值、非法 scope/profile、只读默认、并发两窗口保存、不同手机同名联系人、无连接及模型不可用；测试所有回复入口只读此权威配置（不是仅前端视觉一致），HTTP 错误后重新拉取真实状态。确认 stage/confirm/revision 变化对已批准/未发、已发、未知提交的区别。实际现有 X-PhoneFlow header、模型隐私权限和任务授权约束不变。
