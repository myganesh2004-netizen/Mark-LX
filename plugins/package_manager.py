from plugins._lviii_helper import payload,json_result,approval
import shutil,subprocess
PLUGIN=payload("package_manager","List or manage packages with an OS package manager allow-list.",{"action":{"type":"STRING","enum":["list","install","update","uninstall"]},"package":{"type":"STRING"}} ,["action"])
def run(parameters,player=None,session_memory=None):
    try:
        action=parameters.get("action","list"); pkg=parameters.get("package","")
        manager=next((m for m in ("winget","brew","apt","dnf") if shutil.which(m)),None)
        if not manager:return json_result("failed","package_manager",reason="no supported package manager found")
        if action=="list": cmd=[manager,"list"] if manager=="winget" else [manager,"list"]
        else:
            if not pkg:return json_result("failed","package_manager",reason="package name required")
            if not approval("package_manager","destructive",f"{action} package {pkg}",player):return json_result("failed","package_manager",reason="approval denied")
            verb={"install":"install","update":"upgrade","uninstall":"uninstall"}[action]
            cmd=[manager,verb,pkg]
        r=subprocess.run(cmd,shell=False,capture_output=True,text=True,timeout=90)
        return json_result("done" if r.returncode==0 else "failed","package_manager",returncode=r.returncode,reason=r.stderr[:500] if r.returncode else None,output=r.stdout[:4000])
    except Exception as exc:return json_result("failed","package_manager",reason=str(exc))
