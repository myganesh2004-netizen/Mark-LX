from plugins._lviii_helper import payload,json_result,approval
import subprocess,platform,shutil
PLUGIN=payload("media_control","Control system media playback and volume.",{"action":{"type":"STRING","enum":["play_pause","next","previous","volume"]},"volume":{"type":"INTEGER"}} ,["action"])
def run(parameters,player=None,session_memory=None):
    try:
        action=parameters.get("action","play_pause")
        if platform.system()=="Windows":
            import pyautogui
            key={"play_pause":"playpause","next":"nexttrack","previous":"prevtrack"} .get(action)
            if key:pyautogui.press(key);return json_result("done","media_control",action=action)
        if action=="volume":return json_result("failed","media_control",reason="per-app volume is platform dependent")
        cmd=["playerctl",action.replace("_","-")] if shutil.which("playerctl") else None
        if not cmd:return json_result("failed","media_control",reason="no supported media controller found")
        r=subprocess.run(cmd,shell=False,capture_output=True,text=True,timeout=10)
        return json_result("done" if r.returncode==0 else "failed","media_control",reason=r.stderr[:500] if r.returncode else None)
    except Exception as exc:return json_result("failed","media_control",reason=str(exc))
