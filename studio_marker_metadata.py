"""Pure bounded validation for experimental native program markers."""
import hashlib
import json
import re
import unicodedata

MAX_MARKERS=512
TOKEN=re.compile(r"[a-z0-9][a-z0-9._-]{0,63}\Z")
KINDS={"comment","cue","chapter"}


def marker_digest(markers):
    data=json.dumps(markers,separators=(",",":"),sort_keys=True,allow_nan=False).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def validate_markers(markers,duration):
    if not isinstance(markers,list) or len(markers)>MAX_MARKERS:
        raise ValueError("native marker quota exceeded")
    prior=None
    seen=set()
    for item in markers:
        if not isinstance(item,dict) or set(item)!={"id","frame","label","kind"}:
            raise ValueError("invalid native marker")
        ident,frame,label,kind=(item[k] for k in ("id","frame","label","kind"))
        if not isinstance(ident,str) or not TOKEN.fullmatch(ident) or ident in seen:
            raise ValueError("invalid or duplicate native marker ID")
        if type(frame) is not int or not 0<=frame<duration:
            raise ValueError("native marker frame outside timeline; move or remove it first")
        if (not isinstance(label,str) or not label.strip() or
                any(unicodedata.category(c).startswith("C") for c in label) or
                len(label.encode("utf-8"))>256):
            raise ValueError("invalid native marker label")
        if not isinstance(kind,str) or kind not in KINDS:
            raise ValueError("invalid native marker kind")
        key=(frame,ident)
        if prior is not None and prior>=key:
            raise ValueError("native markers must be ordered by frame and ID")
        prior=key
        seen.add(ident)
