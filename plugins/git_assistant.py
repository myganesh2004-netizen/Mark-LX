from plugins._lviii_helper import payload,json_result,approval
import subprocess
PLUGIN=payload("git_assistant","Run read-only Git operations or approved commit/pull/push.",{"action":{"type":"STRING","enum":["status","diff","message","branch","commit","pull","push"]},"repo":{"type":"STRING"},"message":{"type":"STRING"}} ,["action","repo"])
def run(parameters,player=None,session_memory=None):
    try:
        repo=parameters.get("repo","."); action=parameters.get("action","status")
        if action=="diff": args=["git","diff","--stat"]
        elif action=="message": args=["git","diff","--cached"]
        elif action=="branch": args=["git","branch","--show-current"]
        elif action=="commit":
            if not approval("git_assistant","reversible_write","Create a local Git commit",player):return json_result("failed","git_assistant",reason="approval denied")
            args=["git","commit","-m",parameters.get("message","Update")]
        elif action=="pull": args=["git","pull"]
        elif action=="push":
            if not approval("git_assistant","external_send","Push commits to the configured remote",player):return json_result("failed","git_assistant",reason="approval denied")
            args=["git","push"]
        else: args=["git","status","--short","--branch"]
        r=subprocess.run(args,cwd=repo,shell=False,capture_output=True,text=True,timeout=30)
        return json_result("done" if r.returncode==0 else "failed","git_assistant",returncode=r.returncode,reason=r.stderr[:500] if r.returncode else None,output=r.stdout[:4000])
    except Exception as exc:return json_result("failed","git_assistant",reason=str(exc))
