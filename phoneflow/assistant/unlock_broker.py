"""Local-only, password-free request from a plan worker to the console."""
import json,time
from urllib.parse import urlsplit
from urllib.request import Request,build_opener,ProxyHandler,HTTPRedirectHandler
from urllib.error import URLError

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):raise URLError("Unexpected redirect")

def client(base):
    if not base:return None
    url=urlsplit(base)
    if (url.scheme!="http" or url.hostname!="127.0.0.1" or not url.port
            or url.username or url.password or url.path not in ("","/") or url.query or url.fragment):
        raise ValueError("解锁交接仅限本机控制台")
    opener=build_opener(ProxyHandler({}),NoRedirect())
    endpoint=f"http://127.0.0.1:{url.port}/api/runtime-unlock"
    def unlock(run,stop):
        left=stop.deadline-time.monotonic()
        if stop.is_set() or left<1:return "cancelled"
        body=json.dumps({"plan":run["plan"],"run":run["id"],"epoch":run["epoch"]}).encode()
        req=Request(endpoint,body,{"Content-Type":"application/json","X-PhoneFlow":"console"},method="POST")
        try:
            with opener.open(req,timeout=min(53,left)) as response:
                result=json.loads(response.read(512))
            status=result.get("status")
            if status in {"ready","call","offline","unknown","busy","cancelled","authorization_required","lock_screen_unavailable","unlock_binding_changed","unlock_failed","unlock_internal_error","human","observe"}:
                return status
        except (OSError,ValueError,TypeError,AttributeError):pass
        return "authorization_required"
    return unlock
