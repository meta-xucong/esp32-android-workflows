"""Bounded decoding of an explicitly uploaded, owned local MP4 only.

No URL, platform path, microphone, or arbitrary filesystem input. Known local
kit binary/DLL hashes, forced MOV demuxer, external data refs disabled.
"""
import hashlib,json,math,os,subprocess,tempfile,time
from pathlib import Path
from .publishing import TargetUnavailable

MAX_VIDEO_BYTES=8*1024*1024
MAX_DURATION=60
MAX_FRAME=512*1024
HASHES={
'ffmpeg.exe':'2dfb454b8cc9db3b7eefed46ec853eaa65cf64361fe735e54d2c51d7a22e64df',
'ffprobe.exe':'83c5010bc4fd178c8295712cc23f0b6893cadd6b77526b8b0b3665aeb387ae8d',
'avcodec-63.dll':'d2b16eef646aafff021ad2fffbe400c05cf015a161aefe4ad7e5ae17e9f62220',
'avdevice-63.dll':'1ad420665e802e94e000133391036844071eac49925c2c591cc9541b97f6128a',
'avfilter-12.dll':'7b8236c0c5bfdfc7ca09f877dff7de67bb966b3f667043093676d6752416943a',
'avformat-63.dll':'317de172eb3ed458dabf1e7006bcc554daad9d32079717316adf5ae828f5535c',
'avutil-61.dll':'7e89c3756c65c9ff264d43433b22aa3058f06546ee4092bd124b7ef81de6b33e',
'swresample-7.dll':'eef624305c5a8f48553d5956189cb1f64eef5603616f36f67256cbd26ef91c44',
'swscale-10.dll':'38ded09b3c330fabbf18d343bd09de3a0747ef57e2b9814ceb4ff901ec14fcb3'}


def root():
    if os.name!='nt':return None
    p=Path.home()/'AppData/Local/CodexAppManager/usb-codex-home/codex-agent-kit/runtime/ffmpeg/ffmpeg-n9.0-latest-win64-lgpl-shared-9.0/bin'
    try:return p if p.is_dir() and set(HASHES)<={x.name for x in p.iterdir()} else None
    except OSError:return None


def verified(aborted):
    folder=root()
    if not folder or {x.name for x in folder.iterdir()}-set(HASHES)-{'ffplay.exe'}:raise TargetUnavailable
    for name,expected in HASHES.items():
        p=folder/name
        if p.is_symlink() or not p.is_file():raise TargetUnavailable
        h=hashlib.sha256()
        with p.open('rb') as f:
            while block:=f.read(8*1024*1024):
                if aborted():raise TargetUnavailable
                h.update(block)
        if h.hexdigest()!=expected:raise TargetUnavailable
    return folder


def header(data):
    return isinstance(data,bytes) and 12<=len(data)<=MAX_VIDEO_BYTES and data[4:8]==b'ftyp'


def decode(data,aborted):
    if not header(data):raise TargetUnavailable
    tools=verified(aborted);limit=time.monotonic()+20
    with tempfile.TemporaryDirectory(prefix='phoneflow-owned-video-') as tmp:
        p=Path(tmp);source=p/'owned.mp4';source.write_bytes(data)
        def run(binary,args,output=None,max_size=0):
            if aborted() or time.monotonic()>=limit:raise TargetUnavailable
            process=subprocess.Popen([str(tools/binary),*args],cwd=tools,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                                     creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            try:
                while process.poll() is None:
                    if aborted() or time.monotonic()>=limit or output and output.exists() and output.stat().st_size>max_size:raise TargetUnavailable
                    time.sleep(.1)
                if process.returncode or aborted() or output and (not output.is_file() or not 0<output.stat().st_size<=max_size):raise TargetUnavailable
            finally:
                if process.poll() is None:process.kill();process.wait(4)
        # Force the MOV demuxer; the only input is our temporary copy. External
        # source aliases/data references (including local ones) are disabled.
        common=['-v','error','-protocol_whitelist','file,pipe','-f','mov','-enable_drefs','0','-use_absolute_path','0']
        meta=p/'probe.json'
        run('ffprobe.exe',[*common,'-show_entries','format=duration:stream=codec_type,width,height,duration,avg_frame_rate:stream_disposition=attached_pic','-of','json','-o',str(meta),str(source)],meta,32768)
        try:
            value=json.loads(meta.read_text(encoding='utf8'));streams=value['streams'];duration=float(value['format']['duration'])
            videos=[x for x in streams if x.get('codec_type')=='video'];audios=[x for x in streams if x.get('codec_type')=='audio']
            if (not math.isfinite(duration) or not 0<duration<=MAX_DURATION or len(videos)!=1 or len(audios)>1 or len(streams)!=len(videos)+len(audios)):raise ValueError
            v=videos[0];w=v.get('width');h=v.get('height');a,b=map(int,v['avg_frame_rate'].split('/'))
            if (type(w) is not int or type(h) is not int or not 1<=w<=4096 or not 1<=h<=4096 or not 0<a<=120*b or v.get('disposition',{}).get('attached_pic')!=0):raise ValueError
        except (ValueError,KeyError,TypeError,ZeroDivisionError):raise TargetUnavailable from None
        pcm=None
        if audios:
            out=p/'audio.wav';run('ffmpeg.exe',['-nostdin','-n','-threads','2',*common,'-i',str(source),'-map','0:a:0','-vn','-sn','-dn','-t','60','-ac','1','-ar','16000','-c:a','pcm_s16le',str(out)],out,2*1024*1024);pcm=out.read_bytes()
        frames=[];positions=[]
        # Requested sample times only (not exact decoded frame timestamps).
        for i,fraction in enumerate((.15,.5,.85)):
            at=round(duration*fraction,3);out=p/f'frame-{i}.png'
            run('ffmpeg.exe',['-nostdin','-n','-threads','2','-filter_threads','1',*common,'-ss',str(at),'-i',str(source),'-map','0:v:0','-an','-sn','-dn','-frames:v','1','-vf','scale=540:960:force_original_aspect_ratio=decrease','-c:v','png',str(out)],out,MAX_FRAME)
            frames.append(out.read_bytes());positions.append(at)
        return pcm,tuple(frames),duration,positions
