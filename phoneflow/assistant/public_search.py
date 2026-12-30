"""Provenance of the last public query. No journal lookup can itself press a button."""
import json
from pathlib import Path
import re

from ..device.hid_progress import digest
from ..device.views import bounds, label


def folder(work,device,platform):
    return Path(work)/".local"/"public-review"/digest([device,platform])


def current(directory):
    try:
        key=(directory/"current").read_text("ascii")
        if re.fullmatch("[0-9a-f]{32}",key):return key
    except (OSError,UnicodeError):pass


def receipt(job,word):
    from .public_review import signature
    scope=signature(job.settings,job.link,job.profile,job.config,job.platform)
    return digest(["public-query-v1",job.alias,job.platform,scope,word])


def remember(job,tree):
    """Use only the results read already made for selection. Never promote a reused list."""
    s=job.state
    if (tree is None or s.get("issued_round")!=s["round"] or s.get("flight")
            or getattr(job.phone,"cast_only",False) is not True):return
    s.pop("issued_round")
    height=job.phone.hid.display().height
    headers=[n for n in tree.iter("node") if n.get("package")==job.package and
             n.get("visible-to-user")!="false" and n.get("showing-hint-text")!="true"
             and n.get("class","").endswith(("TextView","EditText"))
             and len(bounds(n))==4 and bounds(n)[3]<=.22*height and label(n)==s["keyword"]]
    # A missing header invalidates older evidence without blocking the normal task.
    from .public_review import save
    path=folder(job.work,job.alias,job.platform)/"last-query"
    try:
        save(path,dict(source=s["id"],round=s["round"],
                       proof=receipt(job,s["keyword"]) if len(headers)==1 else None))
    except OSError:
        try:path.unlink(missing_ok=True)
        except OSError:pass


def prior(job,word):
    """One last observation across CLI and worker, never a search through historical words."""
    s=job.state
    if not word or word==s["keyword"]:return
    directory=folder(job.work,job.alias,job.platform)
    path=directory/"last-query"
    try:
        if path.exists():
            mark=json.loads(path.read_text("utf8"))
            if (re.fullmatch("[0-9a-f]{32}",mark["source"]) and type(mark["round"]) is int
                    and mark["round"]>=1 and mark["proof"]==receipt(job,word)
                    and (mark["source"]!=s["id"] or mark["round"]<s["round"])):
                return mark["source"],mark["round"]
            return
        # M68 has no receipts. Only its most recent completed single-work CLI
        # journal can serve as evidence, never a partial, reused or unrelated job.
        key=current(directory)
        if key==s["id"]:key=s.get("previous_review")
        if not key or key==s["id"] or not re.fullmatch("[0-9a-f]{32}",key):return
        old=json.loads((directory/(key+".json")).read_text("utf8"))
        from .public_review import signature
        scope=signature(job.settings,job.link,job.profile,job.config,job.platform)
        if ((old["id"],old["device"],old["platform"],old["scope"])==(key,job.alias,job.platform,scope)
                and old["version"]==1 and old["stage"]==old["status"]=="done"
                and old["round"]==old["rounds"]==old["posts"]==1 and old["flight"] is None
                and old["sent"]==0 and old["keyword"]==old["post"]["keyword"]==word
                and old["post"]["platform"]==job.platform and old["post"] in old["candidates"]
                and old["total"] is not None and old["completed_pages"]>0
                and not any(e["event"]=="reuse_matching_results" or e.get("choice")=="review.results"
                            for e in old["events"])):
            return key,1
    except (OSError,ValueError,TypeError,KeyError,AttributeError):return
