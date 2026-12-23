"""Visible WeChat media metadata is never a substitute for content."""
import re
import unicodedata

_FILE=re.compile(r'[^/:*?"<>|]{1,180}\.(?:txt|pdf|docx?|xlsx?|pptx?|csv|zip|rar)',re.I)
_DURATION=re.compile(r"([1-9]|[1-5][0-9]|60)\s*(?:[\"″]|''|\u79d2)")
READABLE_EXTS={"txt","pdf","docx","doc"}


def filename(words):
    names=set()
    for word in words:
        if not isinstance(word,str):continue
        value=unicodedata.normalize("NFKC",word.strip())
        value=re.sub(r"[\u00b7\u2022](?=(?:txt|pdf|docx?|xlsx?|pptx?|csv|zip|rar)$)",".",value,flags=re.I)
        if value.startswith("\u6587\u4ef6:"):value=value[3:].strip()
        if chr(92) in value or any(ord(ch)<32 for ch in value):continue
        if value in {".",".."} or "..." in value or "\u2026" in value or not _FILE.fullmatch(value):continue
        names.add(value)
    return next(iter(names)) if len(names)==1 else None


def duration(words):
    values=set()
    for word in words:
        if not isinstance(word,str):continue
        value=word.strip()
        if value.startswith("[\u8bed\u97f3]"):value=value[4:].strip()
        if match:=_DURATION.fullmatch(value):values.add(int(match[1]))
    return next(iter(values)) if len(values)==1 else None


def readable_file(name):
    return isinstance(name,str) and filename([name])==name and name.rsplit(".",1)[-1].lower() in READABLE_EXTS


def semantic_quote(node):
    """Use a separate accessibility description, never ordinary message text."""
    desc=node.get("content-desc","").strip()
    if node.get("text","").strip():return None
    for prefix in ("\u5f15\u7528\u6d88\u606f\uff1a","\u5f15\u7528\u6d88\u606f:"):
        if desc.startswith(prefix):
            value=desc[len(prefix):].strip()
            if value:return value[:2000]
    return None
