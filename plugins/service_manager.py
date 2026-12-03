from plugins._lviii_helper import payload,json_result,approval
import platform,subprocess
PLUGIN=payload("service_manager","Read or change OS services with approval.",{"action":{"type":"STRING","enum":["status","list","start","stop"]},"service":{"type":"STRING"}} ,["action"])
def run(parameters,player=None,session_memory=None):
    action=parameters.get("action","list");name=parameters.get("service","")
    if action=="list":
        if platform.system()=="Windows":cmd=["powershell","-NoProfile","-Command","Get-Service | Select-Object Name,Status | ConvertTo-Json"]
        elif platform.system()=="Linux":cmd=["systemctl","list-units","--type=service","--no-pager"]
        else:cmd=["launchctl","list"]
        r=subprocess.run(cmd,shell=False,capture_output=True,text=True,timeout=20)
        return json_result("done" if r.returncode==0 else "failed","service_manager",output=r.stdout[:4000],reason=r.stderr[:500] if r.returncode else None)
    if not name:return json_result("failed","service_manager",reason="service name required")
    if not approval("service_manager","system_admin",f"{action} service {name}",player):return json_result("failed","service_manager",reason="approval denied")
    if platform.system()=="Windows":
        cmd=["powershell","-NoProfile","-Command",f"Set-Service -Name '{name}' -Status {'Running' if action=='start' else 'Stopped'}"]
    elif platform.system()=="Linux":cmd=["systemctl",action,name]
    else:cmd=["launchctl",{"start":"load","stop":"unload"}[action],name]
    r=subprocess.run(cmd,shell=False,capture_output=True,text=True,timeout=20)
    return json_result("done" if r.returncode==0 else "failed","service_manager",output=r.stdout[:2000],reason=r.stderr[:500] if r.returncode else None)
