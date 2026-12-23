import React, { useEffect, useState } from "react";
import { BorderBeam } from "border-beam";

export const beamPalette = { xhs:"candy", douyin:"ocean", wechat:"forest" };

// Native browser accessibility preferences and page visibility apply to all motion.
export function useMotionAllowed() {
    const [motion,setMotion]=useState(()=>typeof window!=="undefined"&&!document.hidden&&!window.matchMedia("(prefers-reduced-motion: reduce)").matches);
    useEffect(()=>{
        const query=window.matchMedia("(prefers-reduced-motion: reduce)");
        const sync=()=>setMotion(!document.hidden&&!query.matches);
        sync();query.addEventListener("change",sync);document.addEventListener("visibilitychange",sync);
        return()=>{query.removeEventListener("change",sync);document.removeEventListener("visibilitychange",sync);};
    },[]);
    return motion;
}

export function BeamSurface({ children, className="", palette="ocean", size="md", strength=.7, duration=7, active=true, radius=16 }) {
    const motion=useMotionAllowed();
    return <BorderBeam className={`beam-surface ${className}`} size={size} colorVariant={palette} theme="light" strength={strength} duration={duration}
        active={active&&motion} staticColors={palette!=="colorful"} borderRadius={radius} glowSize={.93} brightness={1.42} saturation={1.15}>
        {children}
    </BorderBeam>;
}
