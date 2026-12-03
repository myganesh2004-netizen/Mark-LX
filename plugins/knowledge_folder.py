from plugins._lviii_helper import payload,json_result
PLUGIN=payload("knowledge_folder","Index and search a chosen knowledge folder.",{"action":{"type":"STRING","enum":["index","search"]},"folder":{"type":"STRING"},"query":{"type":"STRING"}} ,["action"])
def run(parameters,player=None,session_memory=None):
    try:
        from core.knowledge import index_folder,search
        action=parameters.get("action","search")
        if action=="index":return json_result("done","knowledge_folder",indexed=index_folder(parameters.get("folder","")))
        rows=search(parameters.get("query",""),20)
        return json_result("done","knowledge_folder",citations=rows)
    except Exception as exc:return json_result("failed","knowledge_folder",reason=str(exc))
