"""Serve the built desktop app on loopback only. No arbitrary commands or local paths."""
import argparse
import json
import mimetypes
import os
import shutil
import webbrowser
from threading import Event,Thread
from urllib.request import Request, urlopen
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid5, NAMESPACE_URL
from urllib.parse import parse_qs, urlsplit

from .access import AccessError
from .catalog import ROOT, RequestError
from .service import Console, description

CLIENT = ROOT / "console/dist/client"
MAX_BODY = 16384


def default_configs(directory):
    """Load local phone profiles while keeping examples out of the console."""
    primary = directory / "local.toml"
    extras = sorted(p for p in directory.glob("local.*.toml") if not p.name.endswith(".example.toml"))
    return ([primary] if primary.is_file() else []) + extras


def instance_id(work, configs):
    """Identify exactly the same local installation, state and config set."""
    paths = [ROOT, work, *configs]
    scope = json.dumps([os.path.normcase(str(Path(p).resolve())) for p in paths])
    return str(uuid5(NAMESPACE_URL, "phoneflow-console:" + scope))


def existing_instance(base, expected):
    try:
        request = Request(base + "api/instance", headers={"X-PhoneFlow": "console"})
        with urlopen(request, timeout=2) as response:
            return json.load(response).get("instance") == expected
    except (OSError, AttributeError, TypeError, ValueError):
        return False


class LocalHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # No keywords, paths or content in access logs.

    def respond(self, code, mime, size):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store" if mime.startswith("application/json") else "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'self'; base-uri 'none'; "
                         "style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'")
        if mime.startswith(("application/vnd", "text/plain")) or mime == "application/json":
            self.send_header("Content-Disposition", "attachment")
        self.end_headers()

    def result(self, value, code=200):
        body = json.dumps(value, ensure_ascii=False).encode()
        self.respond(code, "application/json; charset=utf-8", len(body))
        self.wfile.write(body)

    def reject(self,message,code):
        # Windows may reset the connection on close when a small rejected POST
        # body is unread. Drain only a bounded declared body, never parse it.
        if self.command=="POST" and not self.headers.get("Transfer-Encoding"):
            try:
                size=int(self.headers.get("Content-Length",0))
                if 0<size<=MAX_BODY:
                    self.connection.settimeout(2)
                    try:self.rfile.read(size)
                    finally:self.connection.settimeout(12)
            except (OSError,ValueError):
                pass
        return self.result({"error":message},code)

    def stream(self, path):
        mime = {".js": "text/javascript", ".css": "text/css", ".woff2": "font/woff2", ".txt": "text/plain; charset=utf-8",
                ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                ".json": "application/json"}.get(path.suffix) or mimetypes.guess_type(path.name)[0]
        with path.open("rb") as stream:
            self.respond(200, mime or "application/octet-stream", os.fstat(stream.fileno()).st_size)
            shutil.copyfileobj(stream, self.wfile)

    def dispatch(self):
        site = self.headers.get("Host", "")
        if site != f"127.0.0.1:{self.server.server_port}" or self.headers.get("Origin", "http://" + site) != "http://" + site:
            return self.reject("只允许本机访问。",403)
        url = urlsplit(self.path)
        path = url.path
        get = self.command == "GET"
        if get and not path.startswith("/api/"):
            relative = path.removeprefix("/") or "index.html"
            file = (CLIENT / relative).resolve()
            if file.is_relative_to(CLIENT.resolve()) and file.is_file():
                return self.stream(file)
            return self.result({"error": "页面不存在。"}, 404)
        qs = {k: v[0] for k, v in parse_qs(url.query).items()}
        if not path.startswith("/api/") or path.count("/") != 2:
            return self.reject("找不到该操作。",404)
        app = self.server.local
        action = path.split("/")[-1]
        if get and action == "download":
            return self.stream(app.file(qs.get("token")))
        if self.headers.get("X-PhoneFlow") != "console":
            return self.reject("请通过本机控制台操作。",403)
        if get:
            if action=="device-unlock":
                return self.result(app.access.device_unlocks.view(app.access,qs.get("device")))
            if action=="ai-settings":
                from .ai_settings import view
                return self.result(view(app,qs))
            if action=="social-local-audio-status":
                from .. import local_audio_review
                return self.result(local_audio_review.status(app,qs))
            if action=="social-private":
                from .social_private import view
                return self.result(view(app,qs))
            if action=="mobile-service":
                from .mobile_service import view
                return self.result(view(app,qs.get("device")))
            if action=="wechat-service":
                from .wechat_service import view
                return self.result(view(app,qs.get("device")))
            if action=="remote-status":
                from .remote_status import view
                return self.result(view(app))
            if action=="plans-status":
                from ..assistant.scheduler import Scheduler
                return self.result({"enabled":sum(p["enabled"] for p in Scheduler(app.work).list())})
            if action=="plans":
                from .plans import view
                return self.result(view(app))
            if action in {"douyin-comment-inbox","xhs-comment-inbox"}:
                from .social_comments import listing
                return self.result(listing(app,qs,action.split("-")[0]))
            if action in {"public-interaction","public-interaction-status"}:
                from . import public_interaction as interaction
                return self.result(interaction.get(app,qs) if action=="public-interaction" else interaction.status(app,qs))
            if action in {"wechat-inbox", "wechat-scan-status", "wechat-context"}:
                from . import wechat_inbox
                alias = qs.get("device")
                if action == "wechat-context":
                    return self.result(wechat_inbox.context(app,qs))
                return self.result(wechat_inbox.inbox(app, alias) if action == "wechat-inbox"
                                   else wechat_inbox.status(app, alias, qs.get("id")))
            if action == "phones":
                states = app.keepalive_states()
                return self.result({"phones": [{**phone, **app.device_info(phone["alias"]), "keepalive": states[phone["alias"]]}
                                               for phone in app.access.phones()]})
            if action == "instance":
                return self.result({"instance": self.server.instance})
            if action == "config":
                return self.result(app.options())
            if action == "boards":
                return self.result(app.boards())
            if action == "knowledge":
                from ..assistant import knowledge
                op=qs.get("op","list")
                if op not in {"list","get","lookup","scopes"}:raise RequestError("只读资料操作。")
                return self.result(knowledge.operation(app.work,op,qs))
            if action == "assistant":
                from .assistant import panel
                # Offline reading is narrowly scoped to the explicit linked
                # task. A normal list/profile query still requires a phone.
                from ..presentation import ID
                offline=qs.get("offline")=="1" and bool(ID.fullmatch(qs.get("id", "")))
                if not offline:app.access.require_connection()
                return self.result(panel(app, qs))
            if action == "history":
                return self.result(app.history(qs.get("before")))
            if action == "detail":
                return self.result(app.detail(qs["id"]))
        else:
            length = int(self.headers.get("Content-Length", 0))
            # Human-reviewed Chinese excerpts may use three UTF-8 bytes per
            # character. Only the three explicit, bounded text forms need a
            # larger request envelope; their own schema/length checks apply.
            body_limit=12*1024*1024 if action=="social-local-audio-start" else 9*1024*1024 if action=="knowledge" else 64*1024 if action in {"social-private-preview","social-notification-associate","social-notification-draft"} else MAX_BODY
            if not 0 < length <= body_limit or self.headers.get_content_type() != "application/json":
                return self.reject("请求过大或格式不正确。",400)
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise RequestError("请填写任务表单。")
            if action in {"social-local-audio-start","social-local-audio-cancel"}:
                from .. import local_audio_review
                return self.result(local_audio_review.start(app,body) if action.endswith("-start") else local_audio_review.status(app,body,cancel=True))
            if action in {"social-private-bind","social-private-once","social-private-revoke","social-private-hold","social-private-resolve","social-private-notice","social-private-preview"}:
                from . import social_private
                if action=="social-private-revoke":return self.result(social_private.revoke(app,body))
                if action=="social-private-hold":return self.result(social_private.hold(app,body))
                if action=="social-private-resolve":return self.result(social_private.resolve(app,body))
                return self.result(social_private.start(app,body,action.rsplit("-",1)[-1]))
            if action in {"social-notification-associate","social-notification-draft"}:
                from . import social_private
                return self.result(social_private.link_notice(app,body,draft=action.endswith("-draft")))
            if action=="remote-stop":
                from .remote_status import stop
                return self.result(stop(app,body))
            if action=="plans-stop":
                from ..assistant.scheduler import Scheduler
                paused=Scheduler(app.work).pause_all()
                app.session_unlocks.clear()
                return self.result({"paused":paused})
            if action=="device-unlock":
                return self.result(app.access.device_unlocks.change(app.access,body))
            if action=="runtime-unlock":
                from ..assistant.scheduler import Scheduler
                if set(body)!={"plan","run","epoch"}:raise RequestError("无效的本机计划授权请求")
                sch=Scheduler(app.work)
                run=sch.active_run(body["plan"],body["run"],body["epoch"])
                from .session_unlock import perform_managed
                if run and run["spec"].get("kind")=="mobile_agent" and "wechat" in run["spec"].get("platforms",[]):
                    from ..assistant.mobile_agent import project_wechat
                    run=project_wechat(run)
                return self.result({"status":perform_managed(sch,app.access,run) if run and run["spec"].get("customer_service") else app.session_unlocks.perform(sch,app.access,run) if run else "authorization_required"})
            if action in {"public-ai-draft","wechat-ai-draft"}:
                from .one_shot import generate
                return self.result(generate(app,body,private=action=="wechat-ai-draft"))
            if action=="ai-settings":
                from .ai_settings import change
                return self.result(change(app,body))
            if action=="model-probe":
                from .plans import probe
                return self.result(probe(app,body))
            if action=="mobile-service":
                from .mobile_service import change
                return self.result(change(app,body))
            if action=="wechat-service":
                from .wechat_service import change
                return self.result(change(app,body))
            if action=="plans":
                from .plans import change
                return self.result(change(app,body))
            if action == "knowledge":
                from ..assistant import knowledge
                if body.get("op") not in {"stage","confirm","withdraw"}:raise RequestError("未识别的资料操作。")
                return self.result(knowledge.operation(app.work,body["op"],body))
            if action in {"douyin-comment-disposition","xhs-comment-disposition"}:
                from .social_comments import disposition
                with app.access.target(body.get("device")):
                    return self.result(disposition(app,body,action.split("-")[0]))
            if action in {"public-draft","public-send"}:
                from . import public_interaction as interaction
                return self.result(interaction.save(app,body) if action=="public-draft" else interaction.start(app,body))
            if action in {"wechat-scope", "wechat-scan", "wechat-read", "wechat-draft", "wechat-send", "wechat-manual", "wechat-disposition"}:
                from . import wechat_inbox
                if action == "wechat-disposition":
                    return self.result(wechat_inbox.disposition(app,body))
                if action == "wechat-manual":
                    return self.result(wechat_inbox.manual(app,body))
                if action == "wechat-send":
                    return self.result(wechat_inbox.send(app,body))
                if action == "wechat-draft":
                    return self.result(wechat_inbox.draft(app,body))
                return self.result(wechat_inbox.save(app, body) if action == "wechat-scope"
                                   else wechat_inbox.start(app, body, read=action=="wechat-read"))
            if action == "keepalive":
                return self.result(app.toggle_keepalive(body))
            if action == "unlock":
                return self.result(app.access.unlock(body))
            if action == "assistant":
                from .assistant import change
                app.access.require_connection()
                return self.result(change(app, body))
            if action in {"board-create", "board-save", "board-remove", "save", "delete"}:
                app.access.require_connection()
            if action == "start":
                return self.result(app.start(body))
            if action in {"board-create", "board-save", "board-remove","board-stop-batch"}:
                return self.result(app.board_panel.change(action, body))
            if action in {"resume", "stop", "export", "repair"}:
                return self.result(app.action(action, body))
            if action in {"save", "delete"}:
                return self.result(app.templates.update(body, remove=action == "delete"))
            if action == "open":
                app.file(body["token"], launch=True)
                return self.result({"opened": True})
        self.result({"error": "找不到该操作。"}, 404)

    def handle_request(self):
        self.connection.settimeout(12)
        try:
            self.dispatch()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except AccessError as exc:
            self.result({"error": str(exc), "phone": exc.status, "challenge": exc.token}, 409)
        except Exception as exc:
            self.result({"error": description(exc)}, 400)

    do_GET = do_POST = handle_request


class Desktop(ThreadingHTTPServer):
    allow_reuse_address = False

    def __init__(self, work, configs, port):
        super().__init__(("127.0.0.1", port), LocalHandler)
        configs = tuple(configs)
        self.instance = instance_id(work, configs)
        self.local = Console(work, configs)
        self.local.unlock_broker_url=f"http://127.0.0.1:{self.server_port}"
        self.local.keepalive_states()
        from ..assistant.scheduler import Scheduler
        from ..assistant_worker import launch,supervise
        if any(p["enabled"] for p in Scheduler(work).list()):launch(work,broker_url=self.local.unlock_broker_url)
        self._watch_stop=Event()
        self._watch_thread=Thread(target=supervise,args=(work,self._watch_stop,self.local.unlock_broker_url),kwargs={"session_unlocks":self.local.session_unlocks},daemon=True,name="phoneflow-worker-watch")
        self._watch_thread.start()

    def server_close(self):
        stop=getattr(self,"_watch_stop",None)
        if stop is not None:
            stop.set()
            self._watch_thread.join(timeout=2)
        local=getattr(self,"local",None)
        if local is not None:local.session_unlocks.clear()
        super().server_close()


def main():
    parser = argparse.ArgumentParser(description="PhoneFlow 本地控制台")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--work-dir", type=Path, default=Path(os.getenv("PHONEFLOW_WORK_DIR", ROOT)))
    parser.add_argument("--config", type=Path, action="append")
    parser.add_argument("--open", action="store_true")
    args = parser.parse_args()
    if not (CLIENT / "index.html").is_file():
        parser.error("请先在 console 目录执行 npm run build。")
    configs = args.config or default_configs(args.work_dir / "config")
    try:
        server = Desktop(args.work_dir, configs, args.port)
    except OSError as exc:
        # Reopening the shortcut should focus the existing console, never start a second runner.
        if args.open:
            base = f"http://127.0.0.1:{args.port}/"
            if existing_instance(base, instance_id(args.work_dir, configs)):
                webbrowser.open(base)
                return
        parser.error(f"无法启动本地控制台（{type(exc).__name__}），请检查端口或工作目录。")
    url = f"http://127.0.0.1:{server.server_port}/"
    print("PhoneFlow  " + url, flush=True)
    if args.open:
        webbrowser.open(url)
    with server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
