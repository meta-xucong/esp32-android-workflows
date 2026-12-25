import React, {createContext, useContext, useLayoutEffect, useState} from "react";
import {Moon, Sun, Pause, Play} from "@phosphor-icons/react";

export const Appearance = createContext({light:false, paused:false,toggle:()=>{}});
const preferenceKey = "phoneflow.appearance";
function preference(){
    try {
        const saved=JSON.parse(localStorage.getItem(preferenceKey));
        return {light:saved?.light===true,paused:saved?.paused===true};
    } catch { return {light:false,paused:false}; }
}

export function AppearanceProvider({children}){
    const [prefs, setPrefs]=useState(preference);
    useLayoutEffect(()=>{
        const root=document.documentElement;
        root.dataset.theme=prefs.light?"light":"dark";
        root.dataset.motion=prefs.paused?"paused":"auto";
        const color=document.querySelector('meta[name="theme-color"]');
        if(color)color.content=prefs.light?"#f3f7fb":"#060b15";
        try { localStorage.setItem(preferenceKey,JSON.stringify(prefs)); } catch { /* private window */ }
    },[prefs]);
    function toggle(key){setPrefs(prev=>({...prev,[key]:!prev[key]}));}
    return <Appearance.Provider value={{...prefs,toggle}}>{children}</Appearance.Provider>;
}

export function ThemeButton(){
    const {light,toggle}=useContext(Appearance);
    const hint=light?"切换深色模式":"切换浅色模式";
    return <button type="button" className="theme-toggle" onClick={()=>toggle("light")}
        title={hint} aria-label={hint}>{light?<Moon/>:<Sun/>}</button>;
}

export function MotionButton(){
    const {paused,toggle}=useContext(Appearance);
    const hint=paused?"播放动效":"暂停动效";
    return <button type="button" className="motion-toggle" title={hint} aria-label={hint}
        onClick={()=>toggle("paused")}>{paused?<Play weight="fill"/>:<Pause weight="fill"/>}</button>;
}
