from plugins._lviii_helper import payload,json_result,approval
PLUGIN=payload("window_manager","List or arrange desktop windows.",{"action":{"type":"STRING","enum":["list","move","resize","minimize","snap"]},"title":{"type":"STRING"},"x":{"type":"INTEGER"},"y":{"type":"INTEGER"},"width":{"type":"INTEGER"},"height":{"type":"INTEGER"}} ,["action"])
def run(parameters,player=None,session_memory=None):
    try:
        import psutil
        action=parameters.get("action","list")
        if action=="list":
            names=sorted({p.name() for p in psutil.process_iter(["name"]) if p.info.get("name")})
            return json_result("done","window_manager",processes=names[:100])
        if not approval("window_manager","reversible_write","Change a desktop window position or state",player):return json_result("failed","window_manager",reason="approval denied")
        try:
            import pygetwindow as gw
            matches=gw.getWindowsWithTitle(parameters.get("title","")) if parameters.get("title") else []
            if not matches:return json_result("failed","window_manager",reason="no matching window")
            w=matches[0]
            if action=="move":w.moveTo(int(parameters.get("x",0)),int(parameters.get("y",0)))
            elif action=="resize":w.resizeTo(int(parameters.get("width",800)),int(parameters.get("height",600)))
            elif action=="minimize":w.minimize()
            elif action=="snap":w.maximize() if int(parameters.get("x",0))==-1 else w.moveTo(0,0)
            return json_result("done","window_manager",title=w.title,action=action)
        except ImportError:return json_result("failed","window_manager",reason="window manager support is unavailable on this OS")
    except Exception as exc:return json_result("failed","window_manager",reason=str(exc))
