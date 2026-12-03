from plugins._lviii_helper import payload,json_result
PLUGIN=payload("translator","Translate text using the configured model or return a clear unavailable result.",{"text":{"type":"STRING"},"target":{"type":"STRING","default":"Tamil"}} ,["text","target"])
def run(parameters,player=None,session_memory=None):
    try:
        from core import gemini
        text=parameters.get("text","");target=parameters.get("target","Tamil")
        result=gemini.text(f"Translate faithfully into {target}. Return only translation:\n{text}",tier=gemini.FAST)
        if not result:return json_result("failed","translator",reason="translation model unavailable")
        return json_result("done","translator",translation=result,target=target)
    except Exception as exc:return json_result("failed","translator",reason=str(exc))
