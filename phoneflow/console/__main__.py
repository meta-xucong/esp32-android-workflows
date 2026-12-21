"""Serve the built desktop app on loopback only. No arbitrary commands or local paths."""
import argparse
import json
import mimetypes
import os
import shutil
import webbrowser
from urllib.request import Request, urlopen
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .access import AccessError
from .catalog import ROOT, RequestError
from .service import Console, description

CLIENT = ROOT / "console/dist/client"
MAX_BODY = 16384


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
            return self.result({"error": "只允许本机访问。"}, 403)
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
            return self.result({"error": "找不到该操作。"}, 404)
        app = self.server.local
        action = path.split("/")[-1]
        if get and action == "download":
            app.access.require_connection()
            return self.stream(app.file(qs.get("token")))
        if self.headers.get("X-PhoneFlow") != "console":
            return self.result({"error": "请通过本机控制台操作。"}, 403)
        if get:
            if action == "phones":
                return self.result({"phones": app.access.phones()})
            if action == "config":
                return self.result(app.options())
            if action == "boards":
                return self.result(app.boards())
            if action == "assistant":
                from .assistant import panel
                app.access.require_connection()
                return self.result(panel(app, qs))
            if action == "history":
                return self.result(app.history(qs.get("before")))
            if action == "detail":
                return self.result(app.detail(qs["id"]))
        else:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= MAX_BODY or self.headers.get_content_type() != "application/json":
                raise RequestError("请求过大或格式不正确。")
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise RequestError("请填写任务表单。")
            if action == "unlock":
                return self.result(app.access.unlock(body))
            if action == "assistant":
                from .assistant import change
                app.access.require_connection()
                return self.result(change(app, body))
            if action in {"board-create", "board-save", "board-remove", "save", "delete", "open", "export"}:
                app.access.require_connection()
            if action == "start":
                return self.result(app.start(body))
            if action in {"board-create", "board-save", "board-remove"}:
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
        self.local = Console(work, configs)


def main():
    parser = argparse.ArgumentParser(description="PhoneFlow 本地控制台")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--work-dir", type=Path, default=Path(os.getenv("PHONEFLOW_WORK_DIR", ROOT)))
    parser.add_argument("--config", type=Path, action="append")
    parser.add_argument("--open", action="store_true")
    args = parser.parse_args()
    if not (CLIENT / "index.html").is_file():
        parser.error("请先在 console 目录执行 npm run build。")
    try:
        server = Desktop(args.work_dir, args.config or [ROOT / "config/local.toml"], args.port)
    except OSError as exc:
        # Reopening the shortcut should focus the existing console, never start a second runner.
        if args.open and not args.config:
            base = f"http://127.0.0.1:{args.port}/"
            try:
                request = Request(base + "api/config", headers={"X-PhoneFlow": "console"})
                with urlopen(request, timeout=2) as response:
                    if "cross_platform_review" in json.load(response)["names"]:
                        webbrowser.open(base)
                        return
            except (OSError, KeyError, TypeError, ValueError):
                pass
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
