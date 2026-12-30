"""Per-display movement and press tests on the dedicated neutral surface."""
from dataclasses import asdict,replace
from statistics import median
import re
import time

from . import ble_observation as obs, hid_cursor
from .ble_navigation import LinkError
from .hid_control import HidUnavailable, controller, guard
from .hid_profile import Display,CORNER_RATES,RAPID_RATES,GUIDED

PACKAGE="org.phoneflow.hidcal"

def _profile(display):
    return {key:value for key,value in asdict(display).items() if value}


def _estimate(samples,axis,extent):
    scale=[sent[axis]*(extent-1)/seen[axis] for sent,seen in samples
           if extent*.07<seen[axis]<extent*.965]
    if len(scale)<2:
        raise HidUnavailable("calibration_insufficient")
    return round(median(scale))


def fit(display,measure,*,known):
    """Estimate each axis, then correct one systematic residual on independent targets."""
    w,h=display.width,display.height
    if w>=h:
        raise HidUnavailable("portrait_required")
    samples=[]
    residuals={}
    def probe(profile,targets):
        errors=[]
        dx=dy=0
        for fx,fy in targets:
            point=round((w-1)*fx),round((h-1)*fy)
            sent=profile.travel(*point)
            actual=measure(profile,point)
            if (len(actual)!=2 or not all(type(v) is int and 0<=v<n for v,n in zip(actual,(w,h)))
                    or samples and samples[-1][1]==actual):
                raise HidUnavailable("calibration_stale")
            samples.append((sent,actual))
            dx=max(dx,abs(actual[0]-point[0]))
            dy=max(dy,abs(actual[1]-point[1]))
            errors.append(max(abs(x-y)/n for x,y,n in zip(point,actual,(w,h))))
        # The winning scale may be the original. Keep its own measured spread.
        old_x,old_y=residuals.get(profile,(0,0))
        residuals[profile]=(max(old_x,dx),max(old_y,dy))
        return max(errors)
    def estimate():
        return replace(display,travel_x=_estimate(samples,0,w),travel_y=_estimate(samples,1,h))

    if known:
        original=probe(display,((.25,.27),(.60,.73),(.90,.16),(.42,.50)))
    else:
        original=None
        probe(display,((.11,.14),(.26,.12),(.18,.27),(.31,.23)))
    candidate=estimate()
    error=probe(candidate,((.84,.19),(.32,.78),(.56,.45)))
    corrected=False
    if error>.024:
        revised=estimate()
        if revised!=candidate:
            corrected=True
            check=probe(revised,((.30,.69),(.89,.22),(.51,.53)))
            if check<error:candidate,error=revised,check
    if known and original<=error:
        candidate,error=display,original
    if error>.06:
        raise HidUnavailable("calibration_unstable")
    dx,dy=residuals[candidate]
    if dx>w*.06 or dy>h*.06:raise HidUnavailable("calibration_unstable")
    return dict(_profile(candidate),error_x=dx,error_y=dy),dict(samples=len(samples),corrected=corrected,
        max_error_px=[dx,dy],
        previous_max_percent=round(original*100,2) if known else None,
        max_percent=round(error*100,2),changed=not known or candidate!=display)


def fit_corners(width,height,measure,*,previous=None,report=None,rapid=False,pixel_first=False):
    """Find the quickest stable cadence using only the neutral test surface."""
    if width>=height:raise HidUnavailable("portrait_required")
    report=report if report is not None else []
    if pixel_first and height-1<=4800:
        # On some Bluetooth stacks short estimates are accelerated even at
        # slow cadence. Test native pixel travel over full runs before fitting
        # a gain. Do not infer one count per pixel from the device name.
        proposal=Display(width,height,width-1,height-1,6)
        try:return _qualify(proposal,measure,report,"native",5)
        except HidUnavailable as exc:
            if str(exc)!="calibration_unstable":raise
            report.append(dict(mode=6,result="native_unstable"))
            # Occasionally adjacent BLE reports are delivered together. If
            # the miss was small, centre the map between nominal travel and
            # the measured gain. Qualify again from scratch at all five sites.
            miss=getattr(exc,"miss",None)
            if miss:
                wanted,actual=miss
                def travel(n,target,seen):
                    dist=min(target,n-1-target)
                    reached=seen if target*2<=n-1 else n-1-seen
                    if dist<.12*n or abs(reached-dist)>.035*dist:return n-1
                    return round((n-1)*(1+dist/reached)/2)
                x,y=(travel(n,t,a) for n,t,a in zip((width,height),wanted,actual))
                if (x,y)!=(width-1,height-1) and max(x,y)<=4800:
                    try:return _qualify(Display(width,height,x,y,6),measure,report,"refined",5)
                    except HidUnavailable as retry:
                        if str(retry)!="calibration_unstable":raise
                        report.append(dict(mode=6,result="refined_unstable"))
    # Probe from the top left to estimate counts. The validation set includes
    # all four corners, the longest run, and a typical lower toolbar target.
    scale=((.14,.17),(.27,.28),(.34,.38))
    verify=((.84,.19),(.32,.78),(.70,.915),(.37,.37),(.50,.50))
    limits=tuple(max(4,min(10,round(d*.004))) for d in (width,height))
    last=None
    def sample(display,fraction,*,estimating=False):
        nonlocal last
        target=tuple(round((d-1)*f) for d,f in zip((width,height),fraction))
        actual=measure(display,target)
        if (not isinstance(actual,tuple) or len(actual)!=2 or
                not all(type(v) is int and 0<=v<d for v,d in zip(actual,(width,height)))):
            raise HidUnavailable("calibration_stale")
        if actual==last:
            if estimating and actual==(width-1,height-1):
                raise HidUnavailable("calibration_insufficient")
            raise HidUnavailable("calibration_stale")
        last=actual
        return target,actual
    for mode in ((*RAPID_RATES,*CORNER_RATES) if rapid else CORNER_RATES):
        last=None
        seed=(previous if previous and (previous.width,previous.height)==(width,height)
              and (previous.step==2 or previous.step in CORNER_RATES or previous.step==mode) else None)
        scale_factor=.75 if mode in RAPID_RATES and (not seed or seed.step!=mode) else 1.
        base=Display(width,height,max(100,round((seed.travel_x if seed else min(4800,width//2))*scale_factor)),
                     max(100,round((seed.travel_y if seed else min(4800,height//2))*scale_factor)),mode)
        samples=[]
        try:
            for pair in scale:
                point,seen=sample(base,pair,estimating=True)
                samples.append((base.travel(*point),seen))
            # At short distances rounding one pixel can bias a fitted full
            # travel by several counts. Keep a proven gain when it still fits.
            def estimate(axis,extent,travel):
                measured=_estimate(samples,axis,extent)
                if seed and all(abs(sent[axis]*(extent-1)/travel-seen[axis])<=1
                                for sent,seen in samples):
                    return travel
                return measured
            proposed=replace(base,travel_x=estimate(0,width,base.travel_x),
                             travel_y=estimate(1,height,base.travel_y))
        except (HidUnavailable,LinkError) as exc:
            if str(exc) not in ("calibration_insufficient","invalid_hid_range"):raise
            report.append({"mode":mode,"result":"insufficient"})
            continue
        errors=[0,0]
        for pair in verify:
            point,seen=sample(proposed,pair)
            errors=[max(e,abs(a-b)) for e,a,b in zip(errors,point,seen)]
            if any(e>limit for e,limit in zip(errors,limits)):break
        else:
            report.append({"mode":mode,"result":"accepted","max_error_px":errors})
            return (dict(_profile(proposed),error_x=errors[0],error_y=errors[1]),
                    dict(samples=len(scale)+len(verify),max_error_px=errors,
                         mode=mode,attempts=report))
        report.append({"mode":mode,"result":"unstable","max_error_px":errors})
    raise HidUnavailable("calibration_unstable")


def hover_scales(w,h,measure):
    """Measure both motion rates without pressing on the viewer. Only a
    later real button-down on the neutral tool can prove post-trim accuracy."""
    if w>=h:raise HidUnavailable("portrait_required")
    def estimate(rate,scale):
        d=Display(w,h,max(100,round(w*scale)),max(100,round(h*scale)),rate)
        samples=[]
        for u,v in ((.19,.20),(.32,.33),(.39,.42)):
            point=round((w-1)*u),round((h-1)*v)
            samples.append((d.travel(*point),measure(d,point)))
        return _estimate(samples,0,w),_estimate(samples,1,h)
    tx,ty=estimate(5,.78)
    cx,cy=estimate(11,.37)
    d=Display(w,h,tx,ty,GUIDED,coarse_x=cx,coarse_y=cy)
    fast=Display(w,h,cx,cy,11)
    corrections=[]
    for u,v in ((.84,.19),(.32,.78),(.70,.89),(.37,.37),(.50,.50)):
        point=round((w-1)*u),round((h-1)*v)
        seen=measure(fast,point)
        try:delta=d.gesture("tap",*point).correction(*seen)
        except LinkError as exc:raise HidUnavailable("calibration_unstable") from exc
        corrections.append(max(map(abs,delta)))
    return _profile(d),dict(samples=11,mode=GUIDED,max_trim_counts=max(corrections))


def viewer_fit(phone,address,*,guided=False):
    """Calibrate with hover only, while the paired viewer has focus.

    Never use a fast free-motion gain for a corner approach. The existing
    neutral calibration APK remains available for older viewers and drag tests.
    """
    if getattr(phone,"cast_only",False) is not True:return None
    hid=controller(phone)
    w,h=phone.size()
    def sample(*,optional=False):
        guard(phone)
        phone.guard_call(force=True)
        if phone.power().status!="ready" or phone.size()!=(w,h) or phone.state()["rotation"]!=0:
            raise HidUnavailable("calibration_surface_changed")
        data=phone.board(address)
        if optional and "hover_x" not in data and "hover_y" not in data:return None
        n,x,y=(data.get(k) for k in ("hover","hover_x","hover_y"))
        if (not phone.composite() or any(type(i) is not int for i in (n,x,y)) or n<0
                or not (-1<=x<w and -1<=y<h)):
            raise HidUnavailable("calibration_surface_changed")
        return n,x,y
    if sample(optional=True) is None:return None
    def measure(display,target):
        before=sample()[0]
        receipt=hid._send_batch((display.gesture("point",*target),),lambda:sample()[0]==before)
        if not receipt:raise HidUnavailable("calibration_stale")
        phone.pause(.22)
        n,x,y=sample()
        if n<=before or min(x,y)<0:raise HidUnavailable("calibration_stale")
        return x,y
    if guided and phone.state().get("pointer_meter") is True:
        profile,details=hover_scales(w,h,measure)
    else:
        profile,details=fit_corners(w,h,measure,pixel_first=True)
    return profile,dict(details,surface="cast_viewer",presses=0)


def qualify_guided(proposal,measure,report,*,reused=False):
    """Requalify a handset's own saved scales only on the calibration surface."""
    return _qualify(proposal,measure,report,"reused" if reused else "accepted",5 if reused else 8)


def _qualify(proposal,measure,report,result,count):
    w,h=proposal.width,proposal.height
    error=[0,0]
    for fx,fy in ((.84,.19),(.32,.78),(.70,.915),(.37,.37),(.50,.50)):
        point=round((w-1)*fx),round((h-1)*fy)
        actual=measure(proposal,point)
        if (not isinstance(actual,tuple) or len(actual)!=2
                or not all(type(v) is int and 0<=v<d for v,d in zip(actual,(w,h)))):
            raise HidUnavailable("calibration_unstable")
        error=[max(e,abs(a-b)) for e,a,b in zip(error,point,actual)]
        if any(e>max(4,min(10,round(d*.004))) for e,d in zip(error,(w,h))):
            failure=HidUnavailable("calibration_unstable")
            failure.miss=point,actual
            raise failure
    report.append(dict(mode=proposal.step,result=result,max_error_px=error))
    return (dict(_profile(proposal),error_x=error[0],error_y=error[1]),
            dict(samples=count,max_error_px=error,mode=proposal.step,attempts=report))


def fit_guided(precision,measure,report):
    """Use a separately measured fast scale and qualify the complete gesture."""
    w,h=precision.width,precision.height
    if w>=h or precision.step!=5:raise HidUnavailable("calibration_insufficient")
    fast=Display(w,h,max(100,round(.75*precision.travel_x)),max(100,round(.75*precision.travel_y)),11)
    def target(fx,fy):return round((w-1)*fx),round((h-1)*fy)
    samples=[]
    for fx,fy in ((.14,.17),(.27,.28),(.34,.38)):
        point=target(fx,fy)
        samples.append((fast.travel(*point),measure(fast,point)))
    proposal=replace(precision,step=GUIDED,coarse_x=_estimate(samples,0,w),coarse_y=_estimate(samples,1,h))
    return qualify_guided(proposal,measure,report)


def fit_up(display,measure):
    """Fit vertical button-down travel independently of free motion acceleration."""
    estimates={}
    trials=[]
    for name,ms in (("up_slow",520),("up_fast",300)):
        gain=getattr(display,name) or estimates.get("up_slow") or display.travel_y
        best=None
        low=high=None
        near=[]
        tolerance=max(7,round(display.height*.005))
        for attempt in range(8):
            probe=replace(display,up_slow=gain,up_fast=gain)
            x=round(display.width*.28)
            start=(x,round(display.height*.78))
            end=(x,round(display.height*.38))
            first,last=measure(probe,start,end,ms)
            observed=first[1]-last[1]
            if (observed<=0 or abs(first[0]-x)>14 or abs(first[1]-start[1])>14
                    or abs(last[0]-x)>16 or not 0<=last[1]<display.height):
                raise HidUnavailable("drag_unstable")
            goal=start[1]-end[1]
            err=observed-goal
            trials.append(dict(ms=ms,travel=gain,delta_error=err,end_error=last[1]-end[1]))
            # High pointer acceleration can make a proportional update
            # alternate between over- and undershoot. Interpolate inside the
            # measured bracket. Only the neutral calibration repeats a sample.
            if near or abs(err)<=tolerance:
                near.append(err)
                if len(near)<3 and attempt<7:continue
                err=median(near)
                near=[]
            if best is None or abs(err)<best[0]:best=(abs(err),gain)
            if abs(err)<=max(3,round(display.height*.0015)):break
            if err<0:low=(gain,err)
            else:high=(gain,err)
            if low and high and low[0]<high[0]:
                if high[0]-low[0]<2:break
                new=round(low[0]-low[1]*(high[0]-low[0])/(high[1]-low[1]))
                new=max(low[0]+1,min(high[0]-1,new))
            else:
                new=round(gain*(goal/(goal+err))**.85)
            if new==gain or not 100<=new<=4800:break
            gain=new
        if best[0]>tolerance:
            raise HidUnavailable("drag_unstable")
        estimates[name]=best[1]
    return estimates,trials


def calibrate(phone,*,precise=False,adaptive=False,report=None,rapid=False,guided=None):
    hid=controller(phone)
    previous=hid.link.get("pointer",{})
    # Read the real size even if a stale profile no longer fits.
    if getattr(phone,"cast_only",False) is True:
        w,h=phone.size()
        guided=False
    else:
        raw=phone.shell("wm","size")
        dimensions=re.findall(rb"(?m)^(?:Override|Physical) size:\s*(\d+)x(\d+)\s*$",raw)
        if not dimensions:raise HidUnavailable("display_unavailable")
        w,h=map(int,dimensions[-1])
    known=bool(previous and (previous.get("width"),previous.get("height"))==(w,h))
    if precise and (not known or previous.get("step")!=2):
        # Only a starting estimate for the low-velocity probes. Nothing is
        # saved until independent points verify both axes.
        known=False
        display=Display(w,h,min(2400,w//2),min(2400,h//2),2)
    else:
        display=Display.from_profile(previous,w,h) if known else Display(w,h,w-1,h-1,max(26,(h+239)//240))

    def verify():
        guard(phone)
        if obs.foreground(phone) not in ((PACKAGE,".Measure"),(PACKAGE,PACKAGE+".Measure")):
            raise HidUnavailable("calibration_surface_changed")

    moves=[]
    count=0
    def measure(profile,point):
        nonlocal count
        start=time.monotonic()
        press=profile.step==GUIDED
        hid._send_batch((profile.gesture("tap" if press else "point",*point),),verify)
        moves.append(round((time.monotonic()-start)*1000))
        count+=int(press)
        px,py,down,up,dx,dy=read_surface(phone)
        if (down,up)!=(count,count):raise HidUnavailable("unexpected_press")
        return (dx,dy) if press else (px,py)

    if adaptive or display.step in CORNER_RATES or display.step in RAPID_RATES or display.step==GUIDED:
        if guided is None:guided=display.step==GUIDED
        report=report if report is not None else []
        profile=None
        precision=display.precision()
        if guided and hid_cursor.native(phone):
            if not known or precision.step!=5:
                profile,details=fit_corners(w,h,measure,previous=precision if known else None,report=report)
                precision=Display.from_profile(profile,w,h)
            if precision.step==5:
                try:
                    if known and display.step==GUIDED:
                        try:profile,details=qualify_guided(display,measure,report,reused=True)
                        except (HidUnavailable,LinkError) as stale:
                            if str(stale) not in ("pointer_too_far","calibration_unstable"):raise
                            report.append(dict(mode=GUIDED,result="relearn"))
                            profile,details=fit_guided(precision,measure,report)
                    else:profile,details=fit_guided(precision,measure,report)
                except (HidUnavailable,LinkError) as exc:
                    if str(exc) not in ("pointer_unavailable","pointer_stale","pointer_changed","pointer_too_far",
                            "pointer_outside_display","calibration_insufficient","invalid_hid_range","calibration_unstable"):
                        raise
                    report.append(dict(mode=GUIDED,result=str(exc)))
        if profile is None:
            profile,details=fit_corners(w,h,measure,previous=precision if known else None,report=report,
                                        rapid=rapid or display.step in RAPID_RATES,
                                        pixel_first=getattr(phone,"cast_only",False) is True)
        details.update(last_five_move_ms=moves[-5:],total_samples=len(moves))
        if profile["step"] in RAPID_RATES or profile["step"]==GUIDED:
            def swipe(d,start,end,ms):
                nonlocal count
                hid._send_batch((d.gesture("drag",*start,end=end,ms=ms),),verify)
                count+=1
                px,py,down,up,dx,dy=read_surface(phone)
                if (down,up)!=(count,count):raise HidUnavailable("unexpected_press")
                return (dx,dy),(px,py)
            selected=Display.from_profile(profile,w,h)
            if known and display.up_slow:
                selected=replace(selected,up_slow=display.up_slow,up_fast=display.up_fast)
            gains,trials=fit_up(selected,swipe)
            profile.update(gains)
            details["swipes"]=trials
        return profile,details
    return fit(display,measure,known=known)


def read_surface(phone):
    phone.pause(.32)
    found=[]
    for node in phone.layout(timeout=6).iter("node"):
        if node.get("package")!=PACKAGE:continue
        m=re.fullmatch(r"position (\d+) (\d+) (\d+) (\d+) (\d+) (\d+)",node.get("content-desc",""))
        if m:found.append(tuple(map(int,m.groups())))
    if len(found)!=1:raise HidUnavailable("calibration_unreadable")
    return found[0]
