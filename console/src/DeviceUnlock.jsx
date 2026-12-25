import React,{useEffect,useRef,useState} from "react";
import {api} from "./common";

export function DeviceUnlock({device,label=device}){
 const [state,setState]=useState(null),[error,setError]=useState(""),[busy,setBusy]=useState(false);
 const input=useRef(null),generation=useRef(0);
 useEffect(()=>{const id=++generation.current;setState(null);setError("");setBusy(false);if(input.current)input.current.value="";
  if(device)api("device-unlock?device="+encodeURIComponent(device)).then(s=>{if(id===generation.current)setState(s)},e=>{if(id===generation.current)setError(e.message)});
  return()=>{generation.current++};
 },[device]);
 async function update(op){
  if(busy||!device||!state?.available)return;
  const id=generation.current;setBusy(true);setError("");
  let body={device,op};if(op==="save")body.pin=input.current.value;
  try{const pending=api("device-unlock",body);delete body.pin;if(input.current)input.current.value="";
   const result=await pending;if(id===generation.current)setState(result);
  }catch(e){if(id===generation.current)setError(e.message)}
  finally{if(id===generation.current)setBusy(false)}
 }
 return <div className="device-unlock-inline">
 <form onSubmit={e=>{e.preventDefault();update("save")}}>
  <div className={"device-unlock-field"+(state?.configured?" configured":"")}><input ref={input} type="password" inputMode="numeric" autoComplete="new-password" required minLength={4} maxLength={16} pattern="[0-9]{4,16}" aria-label={label+"锁屏密码（可选）"} placeholder={state?.configured?"已保存 · 可修改":"锁屏密码（可选）"} disabled={!state?.available||busy} title="选填。仅在手机锁屏时使用，密码在本机加密保存。"/>{state?.configured&&<button type="button" className="device-unlock-clear" disabled={busy} onClick={()=>update("clear")} aria-label={"清除"+label+"锁屏密码"} title="清除已保存的密码">×</button>}</div>
  <button type="submit" className="quiet device-unlock-save" disabled={!state?.available||busy} aria-label={"保存"+label+"锁屏密码"}>{busy?"…":"保存"}</button>
 </form>
 {error&&<small className="warn" role="alert">{error}</small>}
 </div>;
}
