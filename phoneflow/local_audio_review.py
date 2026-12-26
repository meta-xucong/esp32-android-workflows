"""Explicit owned local-media review, not platform audio acquisition.

A bounded job never opens a phone or send ledger. Native official Codex is
opt-in, capability-bound and submitted once; local CPU ASR is a pre-submit
fallback. Results are uncertain machine suggestions; no automatic dispatch.
"""
import base64
import hashlib
import io
import json
import os
import re
import sqlite3
import subprocess
import tempfile
import time
import wave
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Event,Thread
from uuid import uuid4
from . import social_private_once as once, social_media_reply as media, social_attachment_review as review, codex_native_media as native_media, owned_video
from .device.queue import Foreground
from .publishing import TargetUnavailable

MAX_SECONDS=60
MAX_BYTES=2*1024*1024
MAX_RUNTIME=95
MAX_JOB_AGE=120
MAX_RESULT=3500
RESULT_TTL=86400
MAX_HISTORY=64
ACTIVE=('queued','running','cancel_requested')
KINDS={'voice','video_attachment'}
MODEL_HASH='394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2'
MODEL_NAME='ggml-large-v3-turbo-q5_0.bin'
RUNTIME_HASHES={
'ggml-base.dll':'4380d5aadfb34a0b7032e953181d0b3f1d1fae7dcf5af4486d5bd5d385a9a518',
'ggml-cpu-alderlake.dll':'9b013068db3b3c429f51cbdfc9d1156da8fbe5f9388c789690e8adafedb23085',
'ggml-cpu-cannonlake.dll':'bb1d1548442402cc1ba08bd805a936845ab52a77607bfa5e2fd0f5356afc0581',
'ggml-cpu-cascadelake.dll':'56b021a78e604edf30852ac6794590b76d550dca45bca19a45feaccaf5867347',
'ggml-cpu-haswell.dll':'d014296c46cdb11eabf7592b1d6cd3be71879b0cc19f82160cb110fc63e2b468',
'ggml-cpu-icelake.dll':'98e55f0031bdc890b47a3ace2b232415be5c3be677889c26b68652ba19ac176b',
'ggml-cpu-sandybridge.dll':'4733f4fc45f395b237180224119b33057f9c2d91fe469887e8fd6e373ddbe57c',
'ggml-cpu-skylakex.dll':'76ada4366a1963d08becd9738db8c4a59cd726cef33bafbe812c146d45a185c9',
'ggml-cpu-sse42.dll':'80255b78fbe1c8edf38e27dec711202603bd071ddeae7ad6a2db3c6e2c53f680',
'ggml-cpu-x64.dll':'e07107a27171f363d7d2e5bb9492761e4fe472edf7b58ab33e902b7176b439bc',
'ggml.dll':'d4eea99809de41d7c02d361373b1201de8ce5fe34d94508000088cb929c882fe',
'whisper-cli.exe':'2caddd9ae83c36d88b988fb31e4d9cc9c0c33010e34e0cb793b682264800c7db',
'whisper.dll':'deaf6a8a9f28ce5cb9365aa2b5b613b44e63cfcfc038bba03502c5233d4758c9'}


def digest(data):return hashlib.sha256(data).hexdigest()


def file_digest(path,aborted=lambda:False):
    h=hashlib.sha256()
    with path.open('rb') as f:
        while block:=f.read(8*1024*1024):
            if aborted():raise TargetUnavailable
            h.update(block)
    return h.hexdigest()


def runtime_root():
    # Local administrator process configuration only, never an HTTP field.
    p=os.environ.get('PHONEFLOW_LOCAL_ASR_ROOT')
    if not p or os.name!='nt':return None
    import ctypes
    try:root=Path(p).resolve()
    except (OSError,ValueError):return None
    # Restrict configured runtime to a local fixed disk, not a UNC/mapped URL.
    return root if root.is_absolute() and len(root.drive)==2 and ctypes.windll.kernel32.GetDriveTypeW(root.anchor)==3 else None


def verified_runtime(aborted=lambda:False):
    root=runtime_root()
    if not root:raise TargetUnavailable
    folder=root/'runtime'/'Release';model=root/MODEL_NAME
    if not folder.is_dir() or {p.name for p in folder.iterdir()}!=set(RUNTIME_HASHES):raise TargetUnavailable
    if model.is_symlink() or model.stat().st_size!=574041195 or file_digest(model,aborted)!=MODEL_HASH:raise TargetUnavailable
    for name,expected in RUNTIME_HASHES.items():
        p=folder/name
        if p.is_symlink() or not p.is_file() or file_digest(p,aborted)!=expected:raise TargetUnavailable
    return folder/'whisper-cli.exe',model


def pcm(value):
    if not isinstance(value,str) or len(value)>4*((MAX_BYTES+2)//3):raise TargetUnavailable
    try:
        raw=base64.b64decode(value,validate=True)
        if not 0<len(raw)<=MAX_BYTES:raise ValueError
        with wave.open(io.BytesIO(raw),'rb') as f:
            n=f.getnframes()
            if (f.getnchannels(),f.getsampwidth(),f.getframerate(),f.getcomptype())!=(1,2,16000,'NONE') or not 1<=n<=MAX_SECONDS*16000:raise ValueError
            samples=f.readframes(n)
            if len(samples)!=n*2 or not any(samples):raise ValueError
        # Canonical PCM container: discard all original metadata, not content.
        out=io.BytesIO()
        with wave.open(out,'wb') as f:
            f.setparams((1,2,16000,0,'NONE','not compressed'));f.writeframes(samples)
        return out.getvalue(),n/16000,digest(raw)
    except (ValueError,TypeError,EOFError,wave.Error):raise TargetUnavailable from None


@contextmanager
def db(work,write=False):
    path=work/'.local';path.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(path/'local-audio-review.sqlite3',timeout=3)) as c:
        c.row_factory=sqlite3.Row
        c.execute("PRAGMA secure_delete=ON")
        c.execute('''CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, platform TEXT,device TEXT,account TEXT,contact TEXT,
            revision TEXT,epoch TEXT,parent TEXT,parent_epoch TEXT,number INTEGER,kind TEXT,asset_hash TEXT,pcm_hash TEXT,duration REAL,
            state TEXT,created REAL,finished REAL,pcm BLOB,result TEXT,requested TEXT DEFAULT 'local',processor TEXT DEFAULT 'local',native_model TEXT,route_ref TEXT,native_sent INTEGER NOT NULL DEFAULT 0,media_evidence TEXT,format TEXT DEFAULT 'wav')''')
        c.execute("CREATE TABLE IF NOT EXISTS native_attempts(attempt_key TEXT PRIMARY KEY,job_id TEXT NOT NULL,created REAL NOT NULL)")
        c.execute("CREATE TABLE IF NOT EXISTS native_payloads(payload_key TEXT PRIMARY KEY,job_id TEXT NOT NULL,created REAL NOT NULL)")
        additions={"requested":"TEXT DEFAULT 'local'","processor":"TEXT DEFAULT 'local'","native_model":"TEXT","route_ref":"TEXT","native_sent":"INTEGER NOT NULL DEFAULT 0","media_evidence":"TEXT","format":"TEXT DEFAULT 'wav'"}
        if not set(additions)<={r[1] for r in c.execute("PRAGMA table_info(jobs)")}:
            c.execute("BEGIN IMMEDIATE");columns={r[1] for r in c.execute("PRAGMA table_info(jobs)")}
            for k,v in additions.items():
                if k not in columns:c.execute(f"ALTER TABLE jobs ADD COLUMN {k} {v}")
            c.commit()
        with c:
            if write:c.execute('BEGIN IMMEDIATE')
            yield c


def identity(app,alias,platform,account,contact):
    from .console.social_private import binding
    b=binding(app,alias,platform)
    matches=[c for c in once.contacts(app.work,platform,b) if c.account==account and c.contact==contact and c.enabled and not c.held and c.epoch]
    if len(matches)!=1 or not b.get('stable'):raise TargetUnavailable
    return matches[0]


def source(work,item,number):
    pending=media.get_pending(work,item.scope)
    if not pending or pending['status']!='media_review' or not pending.get('review_epoch'):raise TargetUnavailable
    choices=review.confirmed_choices(pending['source'])
    matches=[c for c in choices if c['number']==number and c['kind'] in KINDS]
    if len(matches)!=1:raise TargetUnavailable
    return pending,matches[0]['kind']


def current(app,item,row):
    try:
        now=identity(app,item.alias,item.platform,item.account,item.contact)
        p,kind=source(app.work,now,row['number'])
        return (now.scope==item.scope and now.epoch==row['epoch'] and now.revision==row['revision']
                and p['source']==row['parent'] and p['review_epoch']==row['parent_epoch'] and kind==row['kind'] and once.still_allowed(app.work,now))
    except (TargetUnavailable,LookupError,ValueError,OSError):return False


def public(row):
    out={k:row[k] for k in ('id','number','kind','state','duration','result','processor','native_model','format')}
    if row['media_evidence']:
        out['media_evidence']=json.loads(row['media_evidence'])
    return out


def attempt_key(scope,parent_epoch,number,asset):
    return digest(json.dumps([list(scope),parent_epoch,number,asset],separators=(',',':')).encode())


def native_current(app,row):
    if row['requested']!='codex':return True
    route=native_media.route(app.work)
    return route is not None and route.model_id==row['native_model'] and route.fingerprint==row['route_ref']


def capability(work):
    route=native_media.route(work)
    if route:return {'processor':'codex','model':route.model_id,'ref':route.fingerprint,'video':bool(owned_video.root() and 'image' in route.modalities)}
    return {'processor':'local','video':False} if runtime_root() else None


def expire(c,now):
    # Never resume an abandoned job or revive an expired result. The max-age
    # clock fence is complemented by the host-only CPU lease in worker().
    c.execute("UPDATE jobs SET state=CASE WHEN native_sent=1 THEN 'native_unknown' ELSE 'expired' END,finished=?,pcm=NULL,result=NULL,media_evidence=NULL WHERE state IN ('queued','running','cancel_requested') AND (?<created OR ?>created+?)",(now,now,now,MAX_JOB_AGE))
    c.execute("UPDATE jobs SET state='expired',result=NULL,media_evidence=NULL WHERE state='completed' AND (?<finished OR ?>finished+?)",(now,now,RESULT_TTL))
    c.execute("DELETE FROM jobs WHERE state NOT IN ('queued','running','cancel_requested') AND id NOT IN (SELECT id FROM jobs ORDER BY rowid DESC LIMIT ?)",(MAX_HISTORY,))


def binding_ref(pending,item):
    # Distinct occurrence even if the clock or visible labels repeat.
    old=review.review_ref(pending['source'],item.scope,pending['updated'])
    epoch=pending.get('review_epoch')
    return digest(json.dumps([old,epoch,item.epoch,item.revision],separators=(',',':')).encode()) if old and epoch and item.epoch else None


def start(app,body):
    fields={'device','platform','account','contact','review_ref','number','audio','confirmed'}
    extras=set(body)-fields;fmt=body.get('format','wav')
    if not fields<=set(body) or extras not in (set(),{'format'},{'processor','route_ref','native_confirmed'},{'processor','route_ref','native_confirmed','format'}) or fmt not in ('wav','mp4') or body['confirmed'] is not True or type(body['number']) is not int:raise TargetUnavailable
    requested=body.get('processor','local');route=None
    if requested=='codex':
        route=native_media.route(app.work)
        if body.get('native_confirmed') is not True or not route or body.get('route_ref')!=route.fingerprint:raise TargetUnavailable
    elif requested!='local' or extras not in (set(),{'format'}) or not runtime_root():raise TargetUnavailable
    item=identity(app,body['device'],body['platform'],body['account'],body['contact'])
    p,kind=source(app.work,item,body['number'])
    if not binding_ref(p,item) or body['review_ref']!=binding_ref(p,item):raise TargetUnavailable
    if fmt=='mp4':
        v=body['audio']
        if kind!='video_attachment' or not route or not owned_video.root() or 'image' not in route.modalities or not isinstance(v,str) or len(v)>4*((owned_video.MAX_VIDEO_BYTES+2)//3):raise TargetUnavailable
        try:data=base64.b64decode(v,validate=True)
        except (ValueError,TypeError):raise TargetUnavailable from None
        if not owned_video.header(data):raise TargetUnavailable
        duration=None;asset=digest(data)
    else:data,duration,asset=pcm(body['audio'])
    now=time.time();rid=uuid4().hex
    with db(app.work,True) as c:
        expire(c,now)
        existing=c.execute('''SELECT * FROM jobs WHERE platform=? AND device=? AND account=? AND contact=? AND revision=? AND epoch=? AND parent=? AND parent_epoch=? AND number=? AND asset_hash=? AND state IN ('queued','running','cancel_requested','completed','native_unknown') ORDER BY rowid DESC LIMIT 1''',(*item.scope,item.revision,item.epoch,p['source'],p['review_epoch'],body['number'],asset)).fetchone()
        if existing:
            if not current(app,item,existing) or (existing['processor']=='codex' and not native_current(app,existing)):raise TargetUnavailable
            return {**public(existing),'reused':True}
        if requested=='codex' and c.execute('SELECT 1 FROM native_attempts WHERE attempt_key=?',(attempt_key(item.scope,p['review_epoch'],body['number'],asset),)).fetchone():
            from .console.catalog import RequestError
            raise RequestError('本轮这份音轨已提交过原生模型，结果失效，不自动重发。')
        if c.execute("SELECT 1 FROM jobs WHERE state IN ('queued','running','cancel_requested')").fetchone():
            from .console.catalog import RequestError
            raise RequestError('本机正在识别另一条音轨，请稍后再试。')
        # Re-enrollment, source replacement and revocation cannot create a
        # result relevant to the changed scope; worker checks again before read.
        c.execute('''INSERT INTO jobs(id,platform,device,account,contact,revision,epoch,parent,parent_epoch,number,kind,asset_hash,pcm_hash,duration,state,created,finished,pcm,result,requested,processor,native_model,route_ref,format) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',(rid,*item.scope,item.revision,item.epoch,p['source'],p['review_epoch'],body['number'],kind,asset,digest(data),duration,'queued',now,None,None,None,requested,requested,route.model_id if route else None,route.fingerprint if route else None,fmt))
    try:Thread(target=worker,args=(app,item,rid,data),daemon=False,name='local-audio-'+rid[:8]).start()
    except (RuntimeError,OSError):
        with db(app.work,True) as c:c.execute("UPDATE jobs SET state='failed',finished=?,pcm=NULL WHERE id=? AND state='queued'",(time.time(),rid))
        raise TargetUnavailable from None
    return {'id':rid,'number':body['number'],'kind':kind,'state':'queued','duration':duration,'result':None,'processor':requested,'native_model':route.model_id if route else None,'format':fmt}


def row_for(c,rid):
    row=c.execute('SELECT * FROM jobs WHERE id=?',(rid,)).fetchone()
    return dict(row) if row else None


def result_text(path,duration):
    if path.stat().st_size>65536:raise TargetUnavailable
    val=json.loads(path.read_text(encoding='utf-8'))
    segments=val.get('transcription') if isinstance(val,dict) else None
    if not isinstance(segments,list) or not 1<=len(segments)<=64:raise TargetUnavailable
    text=[];end=0
    for seg in segments:
        if not isinstance(seg,dict):raise TargetUnavailable
        s=seg.get('offsets');v=seg.get('text')
        if (not isinstance(s,dict) or type(s.get('from')) is not int or type(s.get('to')) is not int
                or not end<=s['from']<s['to']<=int(duration*1000)+20 or not isinstance(v,str) or not v.strip()
                or any(not x.isprintable() and x not in '\r\n\t' for x in v)):raise TargetUnavailable
        end=s['to'];text.append(v.strip())
    out=' '.join(text)
    if len(out)>MAX_RESULT:raise TargetUnavailable
    # Never turn coarse recognition intervals into a verified transcript;
    # displayed draft is a local machine suggestion, user must review.
    return out


def recognize(data,duration,aborted):
    exe,model=verified_runtime(aborted)
    if aborted():raise TargetUnavailable
    with tempfile.TemporaryDirectory(prefix='phoneflow-local-audio-') as tmp:
        root=Path(tmp);target=root/'result'
        # Verified whisper-cli accepts WAV on stdin; raw audio never reaches disk.
        cmd=[str(exe),'-m',str(model),'-f','-','--no-gpu','-t','2','-l','zh','-oj','-of',str(target)]
        p=subprocess.Popen(cmd,cwd=exe.parent,stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,bufsize=0,
                           creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        failed=Event()
        def feed():
            try:
                remaining=memoryview(data)
                while remaining:
                    n=p.stdin.write(remaining[:65536])
                    if not n:raise OSError('audio pipe closed')
                    remaining=remaining[n:]
            except (OSError,ValueError):failed.set()
            finally:p.stdin.close()
        feeder=Thread(target=feed,daemon=True)
        limit=time.monotonic()+MAX_RUNTIME
        try:
            feeder.start()
            while p.poll() is None:
                if failed.is_set() or aborted():raise TargetUnavailable
                if time.monotonic()>=limit:raise TimeoutError
                time.sleep(.25)
            feeder.join(2)
            if feeder.is_alive() or failed.is_set() or p.returncode or aborted():raise TargetUnavailable
            return result_text(target.with_suffix('.json'),duration)
        finally:
            if p.poll() is None:p.kill();p.wait(5)
            if feeder.ident is not None:feeder.join(2)
            else:p.stdin.close()


def worker(app,item,rid,data):
    # Separate host CPU lock; never the device identity or the phone lease.
    lease=Foreground('phoneflow-local-asr-cpu')
    outcome='failed';text=None;evidence=None;processor='local'
    try:
        if not lease.try_acquire():raise TargetUnavailable
        with db(app.work,True) as c:
            expire(c,time.time());row=row_for(c,rid)
            if not row or row['state']!='queued':raise TargetUnavailable
            c.execute("UPDATE jobs SET state='running' WHERE id=?",(rid,))
        last=0.0;valid=True
        def aborted():
            nonlocal last,valid
            if time.monotonic()-last>=1:
                last=time.monotonic();valid=current(app,item,row) and (row['requested']!='codex' or processor!='codex' or native_current(app,row))
            with db(app.work) as c:latest=c.execute('SELECT state FROM jobs WHERE id=?',(rid,)).fetchone()
            return not valid or not latest or latest['state']!='running' or not 0<=time.time()-row['created']<=MAX_JOB_AGE
        if aborted() or not current(app,item,row) or digest(data)!=row['pcm_hash']:raise TargetUnavailable
        frames=();positions=[];audio_data=data;duration=row['duration']
        if row['format']=='mp4':
            audio_data,frames,duration,positions=owned_video.decode(data,aborted)
            if audio_data is not None:
                try:audio_data,_,_=pcm(base64.b64encode(audio_data).decode())
                except TargetUnavailable:audio_data=None
            if aborted():raise TargetUnavailable
            with db(app.work,True) as c:c.execute("UPDATE jobs SET duration=?,pcm_hash=? WHERE id=? AND state='running'",(duration,digest(audio_data) if audio_data else '',rid))
        if row['requested']=='codex':
            processor='codex';route=native_media.route(app.work)
            if not route or not native_current(app,row):raise TargetUnavailable
            def reserve():
                if aborted() or not current(app,item,row) or not native_current(app,row):raise native_media.Unavailable
                with db(app.work,True) as c:
                    key=attempt_key(item.scope,row['parent_epoch'],row['number'],row['asset_hash'])
                    payload=digest(json.dumps([digest(audio_data) if audio_data else None,[digest(frame) for frame in frames]],separators=(',',':')).encode())
                    payload_key=attempt_key(item.scope,row['parent_epoch'],row['number'],payload)
                    if c.execute('INSERT OR IGNORE INTO native_attempts VALUES(?,?,?)',(key,rid,time.time())).rowcount!=1:raise native_media.Rejected
                    if c.execute('INSERT OR IGNORE INTO native_payloads VALUES(?,?,?)',(payload_key,rid,time.time())).rowcount!=1:raise native_media.Rejected
                    if c.execute("UPDATE jobs SET native_sent=1 WHERE id=? AND state='running' AND native_sent=0",(rid,)).rowcount!=1:raise native_media.Unavailable
            try:
                evidence=native_media.request(route,audio_data,aborted,frames=frames,before_submit=reserve)
                evidence={**evidence,'audio_available':audio_data is not None,'sample_positions_requested':positions,'visual_complete':False,'source':'explicit_owned_local_file'}
                with db(app.work) as c:proof=c.execute('SELECT native_sent FROM jobs WHERE id=?',(rid,)).fetchone()
                if not proof or proof[0]!=1 or not native_current(app,row):raise native_media.Rejected
                text=evidence['speech']
                if evidence['visual']:text+=('\n' if text else '')+'画面抽样：'+'；'.join(evidence['visual'])
                if not text or len(text)>MAX_RESULT:raise native_media.Rejected
            except native_media.Unavailable:
                # No native turn has been attempted: possible local fallback only.
                with db(app.work) as c:sent=c.execute('SELECT native_sent FROM jobs WHERE id=?',(rid,)).fetchone()
                if not sent or sent[0] or aborted() or not native_current(app,row) or not runtime_root():raise TargetUnavailable
                processor='local';evidence=None
                if not audio_data:raise TargetUnavailable
                text=recognize(audio_data,duration,aborted)
        else:
            if not audio_data:raise TargetUnavailable
            text=recognize(audio_data,duration,aborted)
        if not aborted() and current(app,item,row):outcome='completed'
    except native_media.Rejected:outcome='native_unknown'
    except TimeoutError:outcome='timed_out'
    except Exception:pass
    finally:
        try:
            with db(app.work,True) as c:
                expire(c,time.time());latest=row_for(c,rid)
                if latest and latest['state'] in ACTIVE:
                    state='cancelled' if latest['state']=='cancel_requested' else outcome
                    if latest['native_sent'] and state!='completed':state='native_unknown'
                    c.execute('UPDATE jobs SET state=?,finished=?,pcm=NULL,result=?,processor=?,media_evidence=? WHERE id=?',(state,time.time(),text if state=='completed' else None,processor,json.dumps(evidence,ensure_ascii=False) if state=='completed' and evidence else None,rid))
        finally:lease.release()


def status(app,body,*,cancel=False):
    required={'device','platform','account','contact','id'}
    if set(body)!=required or not isinstance(body['id'],str) or not re.fullmatch('[a-f0-9]{32}',body['id']):raise TargetUnavailable
    item=identity(app,body['device'],body['platform'],body['account'],body['contact'])
    with db(app.work,True) as c:
        expire(c,time.time());row=row_for(c,body['id'])
        if not row or tuple(row[k] for k in ('platform','device','account','contact'))!=item.scope or row['epoch']!=item.epoch or row['revision']!=item.revision:raise TargetUnavailable
        if cancel and row['state'] in ('queued','running'):
            c.execute("UPDATE jobs SET state='cancel_requested' WHERE id=?",(row['id'],));row['state']='cancel_requested'
    if not current(app,item,row) or (row['processor']=='codex' and row['state']=='completed' and not native_current(app,row)):raise TargetUnavailable
    return public(row)


def latest(app,item):
    """Read-only local review status, hidden after scope/parent changes."""
    if not item.enabled or item.held:return {}
    with db(app.work,True) as c:
        expire(c,time.time())
        rows=[dict(r) for r in c.execute("SELECT id,platform,device,account,contact,revision,epoch,parent,parent_epoch,number,kind,state,duration,result,processor,native_model,requested,route_ref,media_evidence,format FROM jobs WHERE platform=? AND device=? AND account=? AND contact=? AND revision=? AND epoch=? ORDER BY rowid DESC LIMIT 32",(*item.scope,item.revision,item.epoch))]
    result={}
    for row in rows:
        if row['number'] not in result and current(app,item,row) and (row['processor']!='codex' or row['state']!='completed' or native_current(app,row)):result[row['number']]=public(row)
    return result
