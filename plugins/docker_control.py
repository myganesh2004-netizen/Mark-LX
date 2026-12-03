from plugins._lviii_helper import payload,json_result,approval
import shutil,subprocess
PLUGIN=payload("docker_control","List containers or start/stop them with approval.",{"action":{"type":"STRING","enum":["list","start","stop","logs"]},"container":{"type":"STRING"}} ,["action"])
def run(parameters,player=None,session_memory=None):
    try:
        if not shutil.which("docker"):return json_result("failed","docker_control",reason="Docker is not installed")
        action=parameters.get("action","list"); container=parameters.get("container","")
        if action=="start" or action=="stop":
            if not container:return json_result("failed","docker_control",reason="container required")
            if not approval("docker_control","destructive",f"{action} Docker container {container}",player):return json_result("failed","docker_control",reason="approval denied")
            args=["docker",action,container]
        elif action=="logs":args=["docker","logs","--tail","200",container] if container else ["docker","logs","--tail","200"]
        else:args=["docker","ps","-a","--format","{{.Names}}\\t{{.Status}}"]
        r=subprocess.run(args,shell=False,capture_output=True,text=True,timeout=30)
        return json_result("done" if r.returncode==0 else "failed","docker_control",output=r.stdout[:4000],reason=r.stderr[:500] if r.returncode else None)
    except Exception as exc:return json_result("failed","docker_control",reason=str(exc))
