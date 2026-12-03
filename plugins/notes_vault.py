from plugins._lviii_helper import payload,json_result,approval
from pathlib import Path
import sys,re
base=Path(sys.executable).parent if getattr(sys,"frozen",False) else Path(__file__).resolve().parent.parent
vault=base/"memory"/"notes"
PLUGIN=payload("notes_vault","Create, search or list Markdown notes.",{"action":{"type":"STRING","enum":["create","search","list"]},"title":{"type":"STRING"},"text":{"type":"STRING"},"query":{"type":"STRING"}} ,["action"])
def run(parameters,player=None,session_memory=None):
    try:
        vault.mkdir(parents=True,exist_ok=True);action=parameters.get("action","list")
        if action=="create":
            title=re.sub(r"[^A-Za-z0-9_-]","_",parameters.get("title","note"))[:60]
            if not approval("notes_vault","reversible_write","Create a Markdown note",player):return json_result("failed","notes_vault",reason="approval denied")
            p=vault/(title+".md");p.write_text(str(parameters.get("text","")),encoding="utf-8")
            return json_result("done","notes_vault",path=str(p))
        if action=="search":
            q=str(parameters.get("query","")).lower();rows=[]
            for p in vault.glob("*.md"):
                if q in p.read_text(encoding="utf-8").lower():rows.append(str(p))
            return json_result("done","notes_vault",matches=rows)
        return json_result("done","notes_vault",notes=[p.name for p in vault.glob("*.md")])
    except Exception as exc:return json_result("failed","notes_vault",reason=str(exc))
