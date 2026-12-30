"""Temporary, single-file Wi-Fi delivery for the locally signed Android viewer."""
from argparse import ArgumentParser
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
from ipaddress import IPv4Interface, IPv4Network, IPv4Address
from pathlib import Path
from secrets import token_urlsafe
from socketserver import ThreadingMixIn
from threading import BoundedSemaphore, Event, Thread
from time import monotonic
import io
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
KIT=ROOT/".local"/"m67"
PRIVATE=tuple(map(IPv4Network,("192.168.0.0/16","10.0.0.0/8","172.16.0.0/12")))
LIFETIME=15*60


def wifi():
    cmd="""$ErrorActionPreference='Stop'
    Get-NetAdapter -Physical | Where-Object {
        $_.Status -eq 'Up' -and [int]$_.NdisPhysicalMedium -in 1,9
    } | ForEach-Object {
        Get-NetIPAddress -InterfaceIndex $_.ifIndex -AddressFamily IPv4 -AddressState Preferred |
          ForEach-Object { Write-Output ($_.IPAddress+'/'+$_.PrefixLength) }
    }"""
    result=subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-Command",cmd],
                          capture_output=True,timeout=16,check=True,creationflags=subprocess.CREATE_NO_WINDOW)
    return select(result.stdout.decode("ascii").splitlines())


def select(rows):
    choices=set()
    for row in rows:
        ip=IPv4Interface(row.strip())
        if 16<=ip.network.prefixlen<=30 and any(ip.network.subnet_of(n) for n in PRIVATE):
            choices.add(ip)
    if len(choices)!=1:raise ValueError("wifi")
    return choices.pop()


def artifact(root=KIT):
    path=root/"phoneflow-cast-test.apk"
    payload=path.read_bytes()
    if not payload.startswith(b"PK") or sha256(payload).hexdigest()!=path.with_suffix(".apk.sha256").read_text("ascii").strip():
        raise ValueError("artifact")
    return payload


def qr(url):
    sys.path.insert(0,str(KIT/"qr-lib"))
    try:
        import segno
    finally:
        sys.path.pop(0)
    output=io.BytesIO()
    segno.make(url,error="m",micro=False).save(output,kind="png",scale=9,border=4)
    return output.getvalue()


PAGE="""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>安装 PhoneFlow 本地投屏</title><style>
body{margin:38px auto;max-width:30em;padding:0 24px;font:17px/1.65 system-ui;color:#142e38}
h1{font-size:25px;line-height:1.3}a{display:block;background:#08645e;border-radius:12px;
color:white;text-align:center;text-decoration:none;padding:13px;font-weight:bold}small{color:#526a72}
li{margin:12px 0}ol{padding-left:22px}</style>
<small>PhoneFlow　·　来自你的电脑</small>
<h1>安装本地投屏</h1>
<p>只在自己的测试手机上安装。已配对的电脑可读取你勾选的应用画面和文字，可能含私信。</p>
<a href="PhoneFlow-Cast.apk" download>下载 Android 测试包</a>
<ol><li>下载后点开安装，按手机系统提示确认。</li>
<li>打开「PhoneFlow 本地投屏」，允许检测来电、蓝牙和通知，开启「PhoneFlow 只读观察」。</li>
<li>勾选要用的应用，点「开始本次投屏」，同意共享整个屏幕。</li>
<li>留在投屏首页，在电脑配对向导中输入手机投屏页显示的配对信息。不要发到聊天里。</li></ol>
<small>可随时从手机通知栏停止。鼠标和键盘由 ESP32 提供。</small></html>""".encode("utf8")


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*_):
        pass

    def do_HEAD(self):
        self.respond(False)

    def do_GET(self):
        self.respond(True)

    def respond(self,body):
        server=self.server
        if not server.allowed(self.client_address[0]) or self.headers.get("Host")!=server.host:
            self.send_error(403)
            return
        apk=self.path==server.route+"PhoneFlow-Cast.apk"
        if self.path!=server.route and not apk:
            self.send_error(404)
            return
        payload=server.payload if apk else PAGE
        self.send_response(200)
        self.send_header("Content-Length",str(len(payload)))
        self.send_header("Content-Type","application/vnd.android.package-archive" if apk else "text/html; charset=utf-8")
        if apk:self.send_header("Content-Disposition",'attachment; filename="PhoneFlow-Cast.apk"')
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'")
        self.send_header("Connection","close")
        self.end_headers()
        if body:
            self.wfile.write(payload)
            if apk and self.client_address[0]!=str(server.local.ip):
                print("已提供一份安装包，安装结果以手机为准。",flush=True)


class Transfer(ThreadingMixIn, HTTPServer):
    daemon_threads=True
    allow_reuse_address=False
    def __init__(self,local,payload):
        self.local=local
        self.payload=payload
        self.route="/"+token_urlsafe(18)+"/"
        self.limit=BoundedSemaphore(6)
        self.deadline=monotonic()+LIFETIME
        self.stop=Event()
        super().__init__((str(local.ip),0),Handler)
        self.timeout=.45
        self.host=f"{local.ip}:{self.server_port}"
        self.url="http://"+self.host+self.route

    def allowed(self,source):
        return not self.stop.is_set() and monotonic()<self.deadline and IPv4Address(source) in self.local.network

    def verify_request(self,request,address):
        request.settimeout(4)
        return self.allowed(address[0]) and self.limit.acquire(blocking=False)

    def process_request_thread(self,request,address):
        try:super().process_request_thread(request,address)
        finally:self.limit.release()

    def handle_error(self,*_):
        pass

    def run(self):
        while self.allowed(str(self.local.ip)):
            self.handle_request()


def panel(server,image):
    import tkinter as tk
    window=tk.Tk()
    window.title("PhoneFlow  ·  手机安装")
    window.resizable(False,False)
    window.configure(bg="white")
    def line(msg,size=11):
        label=tk.Label(window,text=msg,font=("Microsoft YaHei UI",size),bg="white",fg="#18343b")
        label.pack(padx=26,pady=4)
        return label
    line("手机连上这台电脑的 Wi-Fi 后扫码",15)
    picture=tk.PhotoImage(data=image)
    tk.Label(window,image=picture,bg="white").pack()
    line("两台手机可扫同一个码。只提供本地投屏安装包。")
    line("安装后打开投屏，按手机提示授权。配对码只在电脑上输入。")
    status=line("")
    def timer():
        remaining=max(0,int(server.deadline-monotonic()))
        if not remaining:
            window.destroy()
            return
        status.configure(text=f"剩余 {remaining//60} 分 {remaining%60:02d} 秒　关闭窗口立即停止下载服务")
        window.after(500,timer)
    tk.Button(window,text="停止提供下载",command=window.destroy,font=("Microsoft YaHei UI",11)).pack(pady=16)
    timer()
    t=Thread(target=server.run,daemon=True)
    t.start()
    try:window.mainloop()
    finally:
        server.stop.set()
        t.join(1)


def main():
    args=ArgumentParser()
    args.add_argument("--print-qr",action="store_true",help="将本次扫码图片放到本机安装包目录")
    mode=args.parse_args()
    payload=artifact()
    with Transfer(wifi(),payload) as server:
        picture=qr(server.url)
        if not mode.print_qr:
            panel(server,picture)
            return
        path=KIT/"PhoneFlow-install.png"
        path.write_bytes(picture)
        print("投屏安装入口已开启，15 分钟后自动关闭。",flush=True)
        try:server.run()
        finally:server.stop.set()


if __name__=="__main__":
    try:main()
    except KeyboardInterrupt:pass
    except (ValueError,OSError,subprocess.SubprocessError,ImportError):
        print("请检查电脑 Wi-Fi、本地投屏安装包和扫码组件。也可通过 USB 文件传输复制安装包。")
        sys.exit(1)
