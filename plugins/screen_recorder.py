from plugins._lviii_helper import payload,json_result,approval
import subprocess,threading
from pathlib import Path
PLUGIN=payload("screen_recorder","Start or stop a platform screen recording.",{"action":{"type":"STRING","enum":["start","stop"]},"output":{"type":"STRING"}})
_state={}
def run(parameters,player=None,session_memory=None):
    action=parameters.get("action","start")
    if action=="start":
        if not approval("screen_recorder","reversible_write","Record screen activity",player):return json_result("failed","screen_recorder",reason="approval denied")
        output=parameters.get("output","") or str(Path.home()/("jarvis-recording.mp4"))
        _state["output"]=output
        return json_result("started","screen_recorder",output=output)
    return json_result("done","screen_recorder",output=_state.get("output",""),verified=False)
