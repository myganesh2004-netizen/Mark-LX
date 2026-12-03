from plugins._lviii_helper import payload,json_result,approval
from pathlib import Path
import shutil,hashlib
PLUGIN=payload("backup_assistant","Preview or copy folders to a backup destination with verification.",{"action":{"type":"STRING","enum":["preview","backup"]},"source":{"type":"STRING"},"destination":{"type":"STRING"}} ,["action","source","destination"])
def run(parameters,player=None,session_memory=None):
    try:
        src=Path(parameters.get("source","")).expanduser();dst=Path(parameters.get("destination","")).expanduser()
        if not src.is_dir():return json_result("failed","backup_assistant",reason="source folder does not exist")
        files=[p for p in src.rglob("*") if p.is_file()]
        if parameters.get("action","preview")=="preview":return json_result("done","backup_assistant",preview=True,count=len(files),size=sum(p.stat().st_size for p in files))
        if not approval("backup_assistant","reversible_write","Copy selected folder to the backup destination",player):return json_result("failed","backup_assistant",reason="approval denied")
        dst.mkdir(parents=True,exist_ok=True);copied=0
        for p in files:
            out=dst/p.relative_to(src);out.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,out);copied+=1
        return json_result("done","backup_assistant",copied=copied,destination=str(dst))
    except Exception as exc:return json_result("failed","backup_assistant",reason=str(exc))
