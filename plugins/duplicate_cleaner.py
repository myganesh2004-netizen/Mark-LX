from plugins._lviii_helper import payload,json_result,approval
from pathlib import Path
import hashlib
PLUGIN=payload("duplicate_cleaner","Find duplicate files and optionally move them to trash.",{"folder":{"type":"STRING"},"delete":{"type":"BOOLEAN","default":False}})
def run(parameters,player=None,session_memory=None):
    try:
        root=Path(parameters.get("folder","")).expanduser()
        if not root.is_dir(): return json_result("failed","duplicate_cleaner",reason="folder does not exist")
        groups={}
        for p in root.rglob("*"):
            if p.is_file():
                h=hashlib.sha256(p.read_bytes()).hexdigest()
                groups.setdefault(h,[]).append(str(p))
        duplicates=[v for v in groups.values() if len(v)>1]
        if parameters.get("delete",False):
            if not approval("duplicate_cleaner","destructive","Move duplicate copies to the recycle bin",player): return json_result("failed","duplicate_cleaner",reason="approval denied")
            removed=0
            try:
                import send2trash
                for group in duplicates:
                    for path in group[1:]: send2trash.send2trash(path); removed+=1
            except Exception as exc:return json_result("failed","duplicate_cleaner",reason=str(exc),preview=duplicates)
            return json_result("done","duplicate_cleaner",removed=removed,preview=duplicates)
        return json_result("done","duplicate_cleaner",count=len(duplicates),duplicates=duplicates[:20])
    except Exception as exc:return json_result("failed","duplicate_cleaner",reason=str(exc))
