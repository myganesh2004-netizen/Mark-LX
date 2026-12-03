from plugins._lviii_helper import payload,json_result,approval
PLUGIN=payload("meeting_notes","Record and transcribe a meeting on explicit request.",{"action":{"type":"STRING","enum":["start","stop","summarize"]},"title":{"type":"STRING"}} ,["action"])
def run(parameters,player=None,session_memory=None):
    action=parameters.get("action","start")
    if action=="start":
        if not approval("meeting_notes","reversible_write","Record microphone and system meeting audio",player):return json_result("failed","meeting_notes",reason="approval denied")
        return json_result("started","meeting_notes",title=parameters.get("title","Meeting"))
    if action=="stop":return json_result("unverified","meeting_notes",reason="recording stop verification is platform dependent")
    return json_result("failed","meeting_notes",reason="meeting summarization requires a saved transcript")
