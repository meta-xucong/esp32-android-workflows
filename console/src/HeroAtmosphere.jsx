import React, { useId } from "react";
import { useMotionAllowed } from "./BeamSurface";

// Original SVG/CSS interpretation of the Background Beams + Aurora visual ideas.
// The daylight traces and dark optical layers are purely decorative.
const tracks = [
    "M18 230 C270 230 268 78 484 92 S698 8 883 5",
    "M65 260 C310 245 315 117 495 105 S676 55 884 25",
    "M98 289 C320 260 350 144 516 123 S702 58 884 56",
    "M154 310 C345 283 380 166 545 143 S738 106 884 84",
    "M225 326 C392 301 431 187 590 161 S765 134 884 114"
];
const nodes = [[471,92],[516,123],[590,161],[742,91],[798,43]];
export function HeroAtmosphere() {
    const motion=useMotionAllowed();
    const id=useId().replace(/[^a-zA-Z0-9_-]/g,"");
    const key=n=>`hero-${id}-${n}`;
    const fill=n=>`url(#${key(n)})`;
    return <div className="hero-atmosphere" aria-hidden="true" data-motion={motion?"on":"off"}>
        <div className="chip-scene">
            <div className="chip-plate"><div className="chip-flux"/><div className="chip-specular"/></div>
        </div>
        <div className="hero-aurora" />
        <svg className="hero-circuit" viewBox="0 0 880 320" preserveAspectRatio="xMaxYMin meet" focusable="false">
            <defs>
                <linearGradient id={key("trace")} x1="0" x2="1" y1="1" y2="0"><stop stopColor="#6486b8" stopOpacity=".02"/><stop offset=".51" stopColor="#367cb9" stopOpacity=".46"/><stop offset="1" stopColor="#7c83d3" stopOpacity=".62"/></linearGradient>
                <linearGradient id={key("pulse")} x1="0" y1="1" x2="1" y2="0"><stop stopColor="#397bd0" stopOpacity="0"/><stop offset=".7" stopColor="#2e9cd9"/><stop offset="1" stopColor="#756ed4"/></linearGradient>
                <radialGradient id={key("core")}><stop stopColor="#d8f6ff" stopOpacity=".85"/><stop offset=".3" stopColor="#81c9fa" stopOpacity=".26"/><stop offset="1" stopColor="#6ca9ef" stopOpacity="0"/></radialGradient>
                <radialGradient id={key("rim")}><stop stopColor="#d6edff" stopOpacity=".9"/><stop offset="1" stopColor="#f4f8fe" stopOpacity=".3"/></radialGradient>
                <pattern id={key("dots")} width="24" height="24" patternUnits="userSpaceOnUse"><circle cx="1" cy="1" r="1" fill="#759ac5" opacity=".3"/></pattern>
                <linearGradient id={key("grid")}><stop stopColor="white" stopOpacity="0"/><stop offset=".54" stopColor="white" stopOpacity=".4"/><stop offset="1" stopColor="white"/></linearGradient>
                <mask id={key("gridmask")}><rect width="880" height="320" fill={fill("grid")}/></mask>
            </defs>
            <rect width="880" height="290" fill={fill("dots")} mask={fill("gridmask")} opacity=".46"/>
            <g fill="none" strokeLinecap="round" strokeLinejoin="round">
                {tracks.map((d,i)=><path key={i} d={d} stroke={fill("trace")} strokeWidth="1"/>)}
                {[0,2,4].map((i,j)=><path key={i} className="hero-signal" d={tracks[i]} pathLength="100" stroke={fill("pulse")} strokeWidth="1.6" strokeDasharray="13 87" style={{animationDelay:`${-j*3.4}s`,animationDuration:`${9+j*1.7}s`}}/>)}
            </g>
            <g className="hero-core" transform="translate(688 102)">
                <circle r="96" fill={fill("core")} opacity=".47"/>
                <ellipse rx="103" ry="35" transform="rotate(-28)" fill="none" stroke="#479cd9" strokeWidth=".8" strokeOpacity=".42"/>
                <ellipse rx="75" ry="36" transform="rotate(46)" fill="none" stroke="#7f79d2" strokeWidth=".75" strokeOpacity=".38"/>
                <circle r="51" fill="none" stroke="#4996d3" strokeDasharray="2 7" strokeOpacity=".5"/>
                <circle className="hero-orbit" r="64" pathLength="100" fill="none" stroke="#218fd0" strokeDasharray="15 85" strokeWidth="1.5" strokeLinecap="round"/>
                <path d="M0 -37 33 -18 33 17 0 38 -33 18 -33 -18Z" fill={fill("rim")} stroke="#488ec5" strokeOpacity=".75" strokeWidth="1.3"/>
                <path d="M0 -22 20 -11 20 11 0 23 -20 11 -20 -11Z" fill="none" stroke="#6795c4" strokeOpacity=".45"/>
                <path d="M0 -37 V-22 M33 -18 20 -11 M33 17 20 11 M0 38 V23 M-33 18 -20 11 M-33 -18 -20 -11" stroke="#709cc8" strokeOpacity=".55" fill="none"/>
                <circle r="6" fill="#2e9cdd" className="hero-core-light"/>
                <circle cx="90" cy="-43" r="2.8" fill="#74b4e4"/>
                <circle cx="-49" cy="52" r="2.5" fill="#847bd4"/>
            </g>
            {nodes.map(([x,y],i)=><g key={i} className="hero-node" style={{animationDelay:`${-i*1.12}s`}}><circle cx={x} cy={y} r="4.2" fill="none" stroke="#468ed0" strokeOpacity=".36"/><circle cx={x} cy={y} r="1.9" fill="#4288c6"/></g>)}
        </svg>
    </div>;
}
