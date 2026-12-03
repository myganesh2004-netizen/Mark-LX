from plugins._lviii_helper import payload,json_result,approval
import json
from pathlib import Path
import sys
base=Path(sys.executable).parent if getattr(sys,"frozen",False) else Path(__file__).resolve().parent.parent
folder=base/"memory"/"macros";folder.mkdir(parents=True,exist_ok=True)
PLUGIN=payload("macro_recorder","Save, list or replay named JSON macro definitions.",{"action":{"type":"STRING","enum":["save","list","replay"]},"name":{"type":"STRING"},"steps":{"type":"ARRAY","items":{"type":"OBJECT"}}} ,["action"])
def run(parameters,player=None,session_memory=None):
    try:
        action=parameters.get("action","list"); name=parameters.get("name","")
        if action=="save":
            if not name:return json_result("failed","macro_recorder",reason="name required")
            if not approval("macro_recorder","reversible_write","Save a keyboard/mouse macro",player):return json_result("failed","macro_recorder",reason="approval denied")
            (folder/(name+".json")).write_text(json.dumps(parameters.get("steps",[]),indent=2),encoding="utf-8")
            return json_result("done","macro_recorder",name=name)
        if action=="replay":
            return json_result("failed","macro_recorder",reason="macro replay requires OS-specific input permissions")
        return json_result("done","macro_recorder",macros=[p.stem for p in folder.glob("*.json")])
    except Exception as exc:return json_result("failed","macro_recorder",reason=str(exc))
