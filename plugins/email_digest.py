from plugins._lviii_helper import payload,json_result,approval
PLUGIN=payload("email_digest","Prepare an inbox digest or a draft; sending requires approval.",{"action":{"type":"STRING","enum":["digest","draft","send"]},"query":{"type":"STRING"},"draft":{"type":"STRING"}} ,["action"])
def run(parameters,player=None,session_memory=None):
    action=parameters.get("action","digest")
    if action=="send":
        if not approval("email_digest","external_send","Send an email",player):return json_result("failed","email_digest",reason="approval denied")
    try:
        from plugins.gmail_control import run as gmail_run
        return gmail_run(parameters,player,session_memory)
    except Exception:
        return json_result("failed","email_digest",reason="gmail_control plugin is unavailable")
