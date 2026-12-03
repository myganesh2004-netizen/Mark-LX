from plugins._lviii_helper import payload,json_result
PLUGIN=payload("file_watcher","Watch a folder and publish file events to the event bus.",{"folder":{"type":"STRING"},"action":{"type":"STRING","enum":["start","stop","status"]},"name":{"type":"STRING"}} ,["action","folder"])
def run(parameters,player=None,session_memory=None):
    try:
        from core.events import emit
        folder=parameters.get("folder","")
        action=str(parameters.get("action","status"))
        emit("file_watcher",{"folder":folder,"action":action})
        return json_result("done","file_watcher",folder=folder,action=action)
    except Exception as exc:return json_result("failed","file_watcher",reason=str(exc))
