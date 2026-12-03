from plugins._lviii_helper import payload,json_result,approval
import subprocess,sys
PLUGIN=payload("startup_manager","List startup entries or prepare enable/disable changes.",{"action":{"type":"STRING","enum":["list","disable","enable"]},"name":{"type":"STRING"}} ,["action"])
def run(parameters,player=None,session_memory=None):
    action=parameters.get("action","list")
    if action=="list":
        if sys.platform=="win32":
            r=subprocess.run(["powershell","-NoProfile","-Command","Get-CimInstance Win32_StartupCommand | Select-Object Name,Command,Location | ConvertTo-Json"],shell=False,capture_output=True,text=True,timeout=20)
            return json_result("done","startup_manager",output=r.stdout[:4000])
        return json_result("done","startup_manager",output="Startup listing requires platform-specific access")
    if not parameters.get("name"):return json_result("failed","startup_manager",reason="startup entry name required")
    if not approval("startup_manager","destructive","Change an OS startup entry",player):return json_result("failed","startup_manager",reason="approval denied")
    return json_result("failed","startup_manager",reason="startup change requires a platform approval helper")
