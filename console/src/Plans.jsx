import React,{useState,useEffect,useRef} from "react";
import {api} from "./common";
import {Unlock} from "./Phone";
import {ReviewForm,ReviewProgress} from "./PublicPlan";
const labels={paused:"已暂停",waiting:"等待下一轮",running:"执行中",completed:"已完成",expired:"已到期或用完次数",cancelled:"已取消"};
const results={done:"已完成",partial:"本轮结束",failed:"本轮失败",cancelled:"已停止",missed:"错过未补跑",interrupted:"进程中断",running:"执行中",scope_changed:"授权或模型变更",device_wait:"等待手机恢复"};
const defaults={interval_minutes:15,days:1,max_runs:8,max_items:20,max_calls:3,seconds:90,window_start:0,window_end:1440,offset_minutes:-new Date().getTimezoneOffset()};
const hhmm=n=>String(Math.floor(n/60)).padStart(2,"0")+":"+String(n%60).padStart(2,"0");
const minutes=v=>{const a=v.split(":").map(Number);return a[0]*60+a[1]};
const fmt=t=>t?new Date(t*1000).toLocaleString("zh-CN",{hour12:false}):"—";
const num=(value,min,max)=>Math.min(max,Math.max(min,Math.round(Number(value)||min)));
export function ModelProbeResult({result}){
 if(!result)return null;
 return <p role="status" className={result.ok?"hint":"warn"}>{result.ok?"连接自检通过：":"未通过："}{result.message}{Number.isFinite(result.elapsed_ms)?`（${result.elapsed_ms} 毫秒）`:""}</p>;
}
export function RecentPlanRuns({recent=[]}){
 return recent.length>1?<details><summary>最近运行记录（{recent.length} 条）</summary><ul>{recent.map((r,i)=><li key={r.due??i}><small>{fmt(r.due)} · {results[r.status]||r.status} · {r.reason||"本轮执行中"} · 模型 {r.used_calls} 次</small></li>)}</ul></details>:null;
}
export function SessionUnlockOption({selected=false,busy=false,onChange,inputRef}){
 return <div className="knowledge-form">
   <label><input type="checkbox" style={{display:"inline",width:"auto",marginRight:8}} checked={selected} disabled={busy}
      onChange={e=>onChange?.(e.target.checked)}/>本次值守授权后台自动解锁（可选）</label>
   {selected&&<label>手机锁屏数字密码<input ref={inputRef} type="password" inputMode="numeric" autoComplete="off" minLength={4} maxLength={16} placeholder="仅保存于本次控制台内存"/><small>密码仅在本机当前运行内存使用；计划暂停、过期、一次解锁失败或控制台重启后失效。来电期间不会解锁。</small></label>}
 </div>
}
export function Plans({phone,refreshKey=0,onStateChange=()=>{}}){
 const [state,setState]=useState(null),[error,fail]=useState(""),[busy,wait]=useState(false),changeRef=useRef(false);
 const [config,setConfig]=useState({endpoint:"local://harness",model:"Dot / Codex 当前会话",provider:"harness",allow_private:false,allow_social_private:false,max_output:1500});
 const [editing,edit]=useState(false),[adding,add]=useState(false),[kind,setKind]=useState("assistant");
 const [probeBusy,setProbeBusy]=useState(false),probeRef=useRef(false),[probe,setProbe]=useState(null);
 const keyInput=useRef(null),[keyVersion,setKeyVersion]=useState(0),[clearKey,setClearKey]=useState(false),[useEnv,setUseEnv]=useState(false);
 function resetKey(){if(keyInput.current)keyInput.current.value="";setKeyVersion(v=>v+1);setClearKey(false);setUseEnv(false);setProbe(null);}
 const [windowed,setWindowed]=useState(false);
 const [wake,setWake]=useState(true),[unlock,askUnlock]=useState(null);
 const [sessionPlan,setSessionPlan]=useState(null),sessionInput=useRef(null);
 useEffect(()=>{if(sessionInput.current)sessionInput.current.value="";setSessionPlan(null)},[phone?.alias]);
 function recoveryOption(p){
   if(!p.session_capable||p.device!==phone?.alias||p.state!=="paused")return null;
   return <SessionUnlockOption selected={sessionPlan===p.id} busy={busy} inputRef={sessionInput}
      onChange={checked=>{if(sessionInput.current)sessionInput.current.value="";setSessionPlan(checked?p.id:null);}}/>;
 }
 const [autoMode,setAutoMode]=useState("draft"),[autoTargets,setAutoTargets]=useState(""),[autoTexts,setAutoTexts]=useState(""),[autoPolicy,setAutoPolicy]=useState(""),[sendLimit,setSendLimit]=useState(3);
 const auto=autoMode!=="draft";
 const [goalOpen,setGoalOpen]=useState(false),[goalText,setGoalText]=useState(""),[goalDevice,setGoalDevice]=useState(""),[goalPlatforms,setGoalPlatforms]=useState([]),[goalCodex,setGoalCodex]=useState(false);
 const [task,setTask]=useState(""),[device,setDevice]=useState(""),[form,setForm]=useState(defaults);
 useEffect(()=>{onStateChange({dirty:editing||adding||goalOpen||!!sessionPlan||!!unlock,busy:busy||probeBusy});return()=>onStateChange({dirty:false,busy:false})},[editing,adding,goalOpen,sessionPlan,unlock,busy,probeBusy,onStateChange]);
 async function load(){const r=await api("plans");setState(r);if(r.model.configured&&!editing)setConfig({endpoint:r.model.endpoint,model:r.model.model,max_output:r.model.max_output,allow_private:r.model.allow_private,allow_social_private:r.model.allow_social_private===true,provider:r.model.provider||"openai"});}
 useEffect(()=>{let alive=true;let timer;
   async function poll(){try{const r=await api("plans");if(!alive)return;setState(r);if(!editing&&r.model.configured)setConfig({endpoint:r.model.endpoint,model:r.model.model,max_output:r.model.max_output,allow_private:r.model.allow_private,allow_social_private:r.model.allow_social_private===true,provider:r.model.provider||"openai"});}
   catch(e){if(alive)fail(e.message)}finally{if(alive)timer=setTimeout(poll,3000)}}
   poll();return ()=>{alive=false;clearTimeout(timer)}
 },[refreshKey,editing]);
 function clearSessionSelection(id){
   if(sessionPlan!==id)return;
   if(sessionInput.current)sessionInput.current.value="";
   setSessionPlan(null);
 }
 async function change(body){if(changeRef.current)return false;changeRef.current=true;wait(true);fail("");const sessionAuth=body.authorize_unlock===true;
   if(body.op==="cancel"||body.op==="pause"||body.op==="recovery"&&body.enabled===false)clearSessionSelection(body.id);
   try{
   const pending=api("plans",body);if(sessionAuth)delete body.unlock_pin;if(body.op==="model")delete body.api_key;
   setState(await pending);return true
 }catch(e){
   if(!sessionAuth&&body.device&&["locked","manual","unknown"].includes(e.phone)){askUnlock({name:"plans",body,challenge:e.challenge,message:e.message});return false}
   fail(e.message);return false
 }finally{if(sessionAuth)delete body.unlock_pin;changeRef.current=false;wait(false)}}
 async function enablePlan(p){
   const body={op:"enable",id:p.id,device:p.device,authorized:true,authorize_auto:!!p.auto};
   if(sessionPlan===p.id&&(p.wake_on_due||p.session_capable)){
     let pin=sessionInput.current?.value||"";
     if(!/^[0-9]{4,16}$/.test(pin)){fail("请输入本次授权的手机锁屏数字密码");return;}
     body.authorize_unlock=true;body.unlock_pin=pin;
     if(sessionInput.current)sessionInput.current.value="";
     pin="";setSessionPlan(null);
   }
   return change(body);
 }
 async function testModel(){
   if(probeRef.current||config.provider!=="openai")return;
   probeRef.current=true;
   const selected={...config},signature=JSON.stringify(selected),keyGeneration=keyVersion;
   const supplied=keyInput.current?.value?.trim();
   setProbeBusy(true);setProbe(null);
   try{setProbe({signature,keyGeneration,result:await api("model-probe",{configuration:selected,authorized:true,...(supplied?{api_key:supplied}:useEnv?{use_environment:true}:{})})});}
   catch(e){setProbe({signature,keyGeneration,result:{ok:false,message:e.message}});}
   finally{probeRef.current=false;setProbeBusy(false);}
 }
 function update(k,v){setForm(f=>({...f,[k]:v}));}
 if(!state)return <section className="helper-summary"><p role="status">正在查看独立 AI 计划…</p>{error&&<p role="alert">{error}</p>}</section>
 const m=state.model;
 const canUseGoalCodex=goalPlatforms.length>0&&!goalPlatforms.includes("wechat")&&state.devices?.some(d=>d.alias===goalDevice&&d.esp32_configured);
 return <section className="helper-summary knowledge-panel">
  <h2>独立 AI 计划</h2><p>独立计划默认仅分析和拟稿；三平台 AI 托管从首页管理。</p>
  <div className="helper-row"><h3>模型连接</h3><button className="quiet" disabled={busy} onClick={()=>{if(!editing&&m.configured)setConfig({endpoint:m.endpoint,model:m.model,max_output:m.max_output,allow_private:m.allow_private,allow_social_private:m.allow_social_private===true,provider:m.provider||"openai"});resetKey();edit(!editing);}}>{editing?"关闭设置":"设置模型"}</button></div>
  <p>{m.configured?(m.provider==="harness"?"本机助手交接："+m.model+"（需当前助手在线读取决策请求）":m.ready?"已配置："+m.model:"已保存接口，尚缺本机模型密钥"):"尚未配置模型，计划不会向外部发送数据。"}</p>
  {editing&&<div className="knowledge-form">
    <label>决策方式<select value={config.provider} onChange={e=>{const provider=e.target.value;resetKey();setConfig(c=>({...c,provider,allow_private:false,allow_social_private:false,endpoint:provider==="harness"?"local://harness":"",model:provider==="harness"?"Dot / Codex 当前会话":""}));}}><option value="harness">当前 Dot / Codex 会话（本机交接）</option><option value="openai">独立 API 模型</option></select></label>
    {config.provider==="harness"?<p className="hint">等待当前助手从本机取出决策请求并返回结果，不需要 API Key；助手离线时本轮超时，不会伪造答复。</p>:<label>服务商 API 地址<input value={config.endpoint} placeholder="https://服务商/v1" onChange={e=>{resetKey();setConfig({...config,endpoint:e.target.value,allow_private:false,allow_social_private:false});}}/></label>}
    <label>模型名称<input value={config.model} onChange={e=>setConfig({...config,model:e.target.value,allow_private:false,allow_social_private:false})}/></label><details><summary>模型输出上限</summary><label>每次最大输出 tokens<input type="number" min="200" max="4000" value={config.max_output} onChange={e=>setConfig({...config,max_output:num(e.target.value,200,4000)})}/></label></details>
    {config.provider==="openai"&&<>
      {m.key_storage?<><label>API Key（远程模型需要）<input ref={keyInput} type="password" autoComplete="new-password" maxLength={4096} disabled={clearKey||useEnv} placeholder={m.provider==="openai"&&m.endpoint===config.endpoint&&m.key_source==="saved"?"已安全保存，留空沿用":"粘贴服务商提供的密钥"} onChange={()=>{setKeyVersion(v=>v+1);setProbe(null);setConfig(c=>({...c,allow_private:false,allow_social_private:false}));}}/></label>
      <small>密钥由当前 Windows 账户加密保护，不显示原文。保存不同接口会移除原密钥，请填写新密钥。本机模型可以不填。</small>
      {m.provider==="openai"&&m.key_source==="saved"&&m.endpoint===config.endpoint&&<label><input type="checkbox" style={{display:"inline",width:"auto",marginRight:8}} checked={clearKey} onChange={e=>{resetKey();setClearKey(e.target.checked);setConfig(c=>({...c,allow_private:false,allow_social_private:false}));}}/>删除这个已保存的密钥</label>}</>:<p className="hint">此系统暂不支持界面保存密钥，可使用本机 PHONEFLOW_MODEL_API_KEY 环境变量；本机模型可以无需密钥。</p>}
      {m.environment_available&&<label><input type="checkbox" style={{display:"inline",width:"auto",marginRight:8}} checked={useEnv} onChange={e=>{resetKey();setUseEnv(e.target.checked);setConfig(c=>({...c,allow_private:false,allow_social_private:false}));}}/>明确使用本机环境变量中的密钥连接此接口</label>}
      {m.provider==="openai"&&m.endpoint===config.endpoint&&m.key_source==="environment"&&<small>当前使用本机环境变量中的密钥，留空沿用；新接口须重新选择密钥方式。</small>}
      <button className="quiet" disabled={probeBusy||clearKey||!config.endpoint.trim()||!config.model.trim()} onClick={testModel}>{probeBusy?"正在测试…":"测试连接（1次）"}</button>
      <small>仅发送一条虚构测试请求，可能消耗少量接口额度，不读取微信或修改已保存设置。</small>
      {probe?.signature===JSON.stringify(config)&&probe.keyGeneration===keyVersion&&<ModelProbeResult result={probe.result}/>}
    </>}
    <label><input type="checkbox" style={{display:"inline",width:"auto",marginRight:8}} checked={config.allow_private} onChange={e=>setConfig({...config,allow_private:e.target.checked})}/>{config.provider==="harness"?"允许当前本机助手读取已授权的微信、抖音、小红书会话，用于客服拟稿":"允许所选模型接收已授权微信会话及本次选定附件内容，用于客服拟稿"}</label>
    {config.provider==="openai"&&<label><input type="checkbox" style={{display:"inline",width:"auto",marginRight:8}} checked={config.allow_social_private===true} onChange={e=>setConfig({...config,allow_social_private:e.target.checked})}/>明确允许将已授权抖音、小红书私信、选定的媒体内容和找帖所需的公开内容与截图发送给当前外部模型 API 用于拟稿</label>}
    {config.provider==="openai"&&<small>此选项默认关闭，与微信授权独立。开启会向所选服务商传输必要内容，可能产生接口费用；更换接口、模型或密钥后需重新授权。</small>}
    <button className="primary" disabled={busy||!config.endpoint.trim()||!config.model.trim()} onClick={async()=>{const key=keyInput.current?.value?.trim();const body={op:"model",configuration:config,...(config.provider==="openai"&&key?{api_key:key}:{}),...(config.provider==="openai"&&clearKey?{clear_key:true}:{}),...(config.provider==="openai"&&useEnv?{use_environment:true}:{})};if(await change(body)){resetKey();edit(false);}}}>保存模型设置</button><small>保存不自动发请求；若改变模型、接口或密钥，相关已启用计划需重新确认。</small>
  </div>}
  <div className="helper-row"><h3>一次性手机目标</h3><button className="quiet" disabled={busy} onClick={()=>setGoalOpen(!goalOpen)}>{goalOpen?"收起":"新建目标任务"}</button></div>
  {goalOpen&&<div className="knowledge-form">
    <label>手机<select value={goalDevice} onChange={e=>{setGoalDevice(e.target.value);setGoalPlatforms([]);setGoalCodex(false)}}><option value="">请选择</option>{(state.devices||[]).map(d=><option key={d.alias} value={d.alias}>{d.label}</option>)}</select></label>
    <fieldset><legend>允许处理的平台</legend>{[["wechat","微信"],["douyin","抖音"],["xhs","小红书"]].map(([k,title])=><label key={k}><input type="checkbox" style={{display:"inline",width:"auto",marginRight:8}} checked={goalPlatforms.includes(k)} onChange={e=>{const checked=e.target.checked;if(k==="wechat")setGoalCodex(false);setGoalPlatforms(p=>checked?[...p,k]:p.filter(x=>x!==k))}}/>{title}</label>)}</fieldset>
    <label>告诉 AI 要做什么<textarea value={goalText} maxLength={1200} placeholder="例如：先看小红书授权消息，再决定是否查看微信" onChange={e=>setGoalText(e.target.value)}/></label>
    <small>仅查看授权会话并拟稿，不会发送；仅支持本机助手。</small>
    {canUseGoalCodex&&
     <label><input type="checkbox" checked={goalCodex} onChange={e=>setGoalCodex(e.target.checked)}/>让本机 Codex 自动选择平台并处理授权会话，仅拟稿</label>}
    <button className="primary" disabled={busy||!goalDevice||!goalPlatforms.length||!goalText.trim()} onClick={async()=>{if(await change({op:"create-mobile-goal",device:goalDevice,platforms:goalPlatforms,goal:goalText.trim(),...(canUseGoalCodex&&goalCodex?{codex:true}:{})})){setGoalOpen(false);setGoalCodex(false);setGoalText("");setGoalPlatforms([]);setGoalDevice("")}}}>保存待启用目标</button>
  </div>}
  <div className="helper-row"><h3>我的计划</h3><button className="primary" disabled={busy} onClick={()=>add(!adding)}>{adding?"关闭":"新建计划"}</button></div>
  {adding&&<div className="knowledge-form">
   <label>处理内容<select value={kind} onChange={e=>{setKind(e.target.value);if(e.target.value==="wechat")setForm(f=>({...f,seconds:240,max_items:5}));else setForm(f=>({...f,seconds:90,max_items:20}));}}><option value="assistant">已有的公开内容助手任务</option><option value="xhs">去小红书找帖拟稿</option><option value="douyin">去抖音找帖拟稿</option><option value="wechat">微信客服未读</option></select></label>
   {["xhs","douyin"].includes(kind)?<ReviewForm model={m} key={kind+"-"+phone?.alias} phone={phone} app={kind} change={change} busy={busy} close={()=>add(false)}/>:<>
   {kind==="assistant"?<label>选择待处理的助手任务<select value={task} onChange={e=>setTask(e.target.value)}><option value="">请选择</option>{state.tasks.map(t=><option key={t.id} value={t.id}>{t.goal} · {t.device}</option>)}</select></label>:<>
   <label>选择已配置客服范围的手机<select value={device} onChange={e=>setDevice(e.target.value)}><option value="">请选择</option>{state.wechat.map(d=><option key={d.alias} value={d.alias}>{d.label||d.alias} · 已指定 {d.count} 个会话</option>)}</select></label>
   <p className="hint">自动使用当前手机 AI 设置中的人设和业务资料。</p>
   <p className="hint">只读已保存的客服范围，需明确授权所选模型接收会话原文。</p>
   <label><input type="checkbox" style={{display:"inline",width:"auto",marginRight:8}} checked={wake} onChange={e=>setWake(e.target.checked)}/>锁屏恢复：有任务时尝试唤醒手机</label>
   <small>无需密码即可恢复时自动继续；安全锁屏默认等待一次性解锁。在启用计划时可选本次内存授权，不写入密码文件，不消耗模型或运行次数。</small>
   <label>回复方式<select value={autoMode} onChange={e=>setAutoMode(e.target.value)}><option value="draft">仅拟稿（默认）</option><option value="dynamic">按授权范围智能回复</option><option value="template">仅发送指定话术</option></select></label>
   {auto&&<><label>允许自动回复哪些联系人（每行一个准确名称）<textarea rows={2} value={autoTargets} onChange={e=>setAutoTargets(e.target.value)}/></label>
      {autoMode==="dynamic"?<label>允许自动回答的事项及转人工条件<textarea rows={4} value={autoPolicy} onChange={e=>setAutoPolicy(e.target.value)} placeholder="例如：只回答已确认的发货安排；缺资料可先询问，退款及报价转人工"/></label>:
      <label>批准的话术原文（每行一条）<textarea rows={3} value={autoTexts} onChange={e=>setAutoTexts(e.target.value)}/></label>}
      <label>整个计划最多自动发送次数<input type="number" min="1" max="20" value={sendLimit} onChange={e=>setSendLimit(e.target.value)}/></label>
      <small>只回复指定的当前会话，不能跨会话或超出授权；未核实的业务事实、未授权回复、结果未知都留给人工处理。</small></>}
   </>}
   <div className="knowledge-scope"><label>每隔（分钟）<input type="number" min="1" max="1440" value={form.interval_minutes} onChange={e=>update("interval_minutes",e.target.value)}/></label><label>运行天数<input type="number" min="1" max="31" value={form.days} onChange={e=>update("days",e.target.value)}/></label></div>
   <details><summary>更多限制</summary>
    <label><input type="checkbox" style={{display:"inline",width:"auto",marginRight:8}} checked={windowed} onChange={e=>{setWindowed(e.target.checked);if(e.target.checked)setForm(f=>({...f,window_start:540,window_end:1080}));else setForm(f=>({...f,window_start:0,window_end:1440}));}}/>仅在指定时段执行</label>
    {windowed&&<div className="knowledge-scope"><label>每天开始时间<input type="time" value={hhmm(form.window_start)} onChange={e=>update("window_start",minutes(e.target.value))}/></label><label>每天结束时间<input type="time" value={hhmm(form.window_end)} onChange={e=>update("window_end",minutes(e.target.value))}/></label></div>}
    <small>按本机当前 UTC 时差（{form.offset_minutes>=0?"+":""}{form.offset_minutes/60} 小时）执行，跨地区时需重新建计划。</small>
    <div className="knowledge-scope"><label>最多运行轮数<input type="number" min="1" max="100" value={form.max_runs} onChange={e=>update("max_runs",e.target.value)}/></label><label>每轮最多条数<input type="number" min="1" max="100" value={form.max_items} onChange={e=>update("max_items",e.target.value)}/></label></div>
    <div className="knowledge-scope"><label>每轮最多模型调用次数<input type="number" min="1" max="10" value={form.max_calls} onChange={e=>update("max_calls",e.target.value)}/></label><label>每轮最长（秒）<input type="number" min="10" max="300" value={form.seconds} onChange={e=>update("seconds",e.target.value)}/></label></div>
   </details>
   <button className="primary" disabled={busy||(kind==="assistant"?!task:!device||auto&&(!autoTargets.trim()||(autoMode==="dynamic"?!autoPolicy.trim():!autoTexts.trim())))} onClick={async()=>{const details={...form,interval_minutes:num(form.interval_minutes,1,1440),days:num(form.days,1,31),max_runs:num(form.max_runs,1,100),max_items:num(form.max_items,1,100),max_calls:num(form.max_calls,1,10),seconds:num(form.seconds,10,300)}; if(await change({op:kind==="wechat"?"create-wechat":"create",task,device,...(kind==="wechat"?{wake_on_due:wake}:{}),...(kind==="wechat"&&auto?{auto:{targets:autoTargets.split("\n").map(v=>v.trim()).filter(Boolean),...(autoMode==="dynamic"?{mode:"dynamic",policy:autoPolicy.trim()}:{texts:autoTexts.split("\n").map(v=>v.trim()).filter(Boolean)}),max_sends:num(sendLimit,1,20)}}:{}),...details}))add(false)}}>创建暂停的计划</button>
   </>}
  </div>}
  {!state.plans.length&&!adding&&<p className="hint">暂无独立 AI 计划。先设置模型，再选择待处理的内容。</p>}
  {state.plans.map(p=><article key={p.id} className="knowledge-detail">
    <div className="helper-row"><h3>{p.name}</h3><span>{labels[p.state]||p.state}</span></div>
    {p.goal&&<>{p.local_codex&&<p>本机 Codex 自动执行，仅拟稿</p>}<p style={{whiteSpace:"pre-wrap",overflowWrap:"anywhere"}}>{p.goal}</p>
      <div className="knowledge-detail"><b>目标进度</b>{[...(p.goal_steps||[]).map(s=>s.platform),...(p.platforms||[]).filter(platform=>!(p.goal_steps||[]).some(s=>s.platform===platform))].map(platform=>{const step=(p.goal_steps||[]).find(x=>x.platform===platform);return <p key={platform}>{({wechat:"微信",douyin:"抖音",xhs:"小红书"})[platform]} · {step?({verified:"已核实",limited:"有限范围",unavailable:"读取未确认",unverified:"已选 · 未获回执"})[step.coverage]:"未检查"}{step&&step.coverage!=="unverified"?` · 拟稿 ${step.drafted} · 待核实 ${step.review}`:""}{step?.parked===0?" · 安全退出未确认":""}</p>})}</div></>}
    <p>使用 {p.device_label||p.device}　每 {p.interval_seconds/60} 分钟　{p.max_runs==null?"直到暂停或停止":"最多 "+p.max_runs+" 次"} · {hhmm(p.window_start)}–{hhmm(p.window_end)}</p>
    {p.kind==="public_review"&&<ReviewProgress plan={p} model={m} phone={phone} busy={busy} enable={enablePlan}>{recoveryOption(p)}</ReviewProgress>}
    {p.session_capable&&p.enabled&&p.session_unlock&&<p>{p.session_unlock_ready?"本次锁屏后可自动解锁":"临时解锁授权已失效，请暂停后重新授权"}</p>}
    <p>下次：{fmt(p.next)}　截止：{fmt(p.end)}　已运行：{p.runs} 次</p>
    {p.auto&&p.kind==="mobile_agent"&&<div className="knowledge-detail"><b>托管平台：{(p.platforms||[]).map(k=>({wechat:"微信",xhs:"小红书",douyin:"抖音"}[k]||k)).join("、")}</b>
      <p>{p.auto.xhs_incoming?"本次范围内新来的一对一私信":"已授权对象 "+p.auto.targets.length+" 位"} · 已提交 {p.send_status?.submitted||0} 条 · 未确认 {p.send_status?.unknown||0} 条</p>
      {p.auto.decider==="codex_session"&&<p>本机 Codex 处理来信。{p.auto.xhs_media||p.auto.media_targets?.length?"可回复文字、表情或转发公开作品。":"只回复文字。"}{p.auto.max_sends==="until_stopped"?"持续回复，直到手动停止。":"本计划合计最多提交 "+p.auto.max_sends+" 次。"}</p>}</div>}
    {p.kind==="mobile_agent"&&recoveryOption(p)}
    {p.auto&&p.kind!=="mobile_agent"&&<div className="knowledge-detail"><b>授权对象：{p.auto.targets.join("、")}</b>{p.auto.mode==="dynamic"?<><p>智能回复授权范围：</p><p style={{whiteSpace:"pre-wrap"}}>{p.auto.policy}</p></>:<><p>已批准的原文：</p><ul>{p.auto.texts.map(t=><li key={t}>{t}</li>)}</ul></>}<p>整个计划最多自动提交 {p.auto.max_sends} 次（已占用 {p.sent_attempts} 次；已提交 {p.send_status?.submitted||0} 次，未知 {p.send_status?.unknown||0} 次，未提交 {p.send_status?.not_submitted||0} 次）</p></div>}
    {p.last&&<p>{results[p.last.status]||p.last.status} · {p.last.reason}（模型 {p.last.used_calls} 次，条目 {p.last.used_items}）</p>}
    <RecentPlanRuns recent={p.recent}/>
    {p.kind==="wechat"&&<div className="knowledge-detail">
      {p.enabled?<p>锁屏恢复：{p.wake_on_due?(p.session_unlock_ready?"本次后台解锁授权有效":p.session_unlock?"本次后台授权已失效，请重新授权":"已开启（需密码时等待一次性解锁）"):"已关闭"}</p>:
       p.state==="paused"&&<label><input type="checkbox" style={{display:"inline",width:"auto",marginRight:8}} checked={p.wake_on_due} disabled={busy} onChange={e=>change({op:"recovery",id:p.id,enabled:e.target.checked})}/>锁屏恢复</label>}
      {!p.enabled&&p.state==="paused"&&p.wake_on_due&&<SessionUnlockOption selected={sessionPlan===p.id} busy={busy} inputRef={sessionInput}
          onChange={checked=>{if(sessionInput.current)sessionInput.current.value="";setSessionPlan(checked?p.id:null);}}/>}
      {p.enabled&&p.wake_on_due&&p.last?.status==="device_wait"&&!p.last.reason?.includes("通话中")&&<button className="quiet" disabled={busy} onClick={()=>change({op:"recover",id:p.id,device:p.device})}>现在解锁手机</button>}
    </div>}
    {!p.enabled&&p.goal&&p.runs>=p.max_runs&&p.state==="paused"&&<p className="hint">本次已领取执行；如需继续，请新建目标任务，原回执保留。</p>}
    {p.enabled?<button className="quiet" disabled={busy} onClick={()=>change({op:"pause",id:p.id})}>暂停计划</button>:p.kind!=="public_review"&&!p.service_plan&&(!p.goal||p.runs<p.max_runs)&&p.state!=="completed"&&p.state!=="expired"&&p.state!=="cancelled"&&<><p className="hint">启用后，{p.goal?"本次目标及选定平台的授权会话":p.kind==="wechat"?"已指定微信会话文字":p.kind==="mobile_agent"?"范围内的私信和必要附件":"原公开内容、本次任务要求与人设"}会交给当前配置的 {m.model||"（未配置）"} {p.local_codex?"本机 Codex":m.provider==="harness"?"本机交接队列":""}，{p.auto?(p.auto.mode==="dynamic"||p.auto.mode==="social_dynamic"?"仅在上述指定联系人及业务授权范围内智能回复，必要时留给人工。":"只有上述指定对象及完全相同的已批准原文才可自动发送。"):"仅分析或拟稿，不对外发消息。"}</p><button className="primary" disabled={busy||!m.ready||(p.goal&&m.provider!=="harness")||(p.session_capable&&p.device!==phone?.alias)||(p.kind==="wechat"&&!m.allow_private)} onClick={()=>enablePlan(p)}>{p.auto?"确认授权并启用":"确认启用"}</button></>}
    {!["completed","expired","cancelled"].includes(p.state)&&<button className="quiet" disabled={busy} onClick={()=>change({op:"cancel",id:p.id})}>取消计划（保留历史）</button>}
  </article>)}
  {error&&<p role="alert">{error}</p>}
  {unlock&&<Unlock request={unlock} ready={false} refresh={()=>{}} close={()=>askUnlock(null)} onDone={result=>{askUnlock(null);setState(result);}}/>}
 </section>
}
