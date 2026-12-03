from plugins._lviii_helper import payload, json_result
PLUGIN=payload("file_index_search","Search the local SQLite file and content index.",{"query":{"type":"STRING"},"folder":{"type":"STRING"},"incremental":{"type":"BOOLEAN","default":True}} ,["query"])
def run(parameters,player=None,session_memory=None):
    try:
        from core.knowledge import search,index_folder
        folder=parameters.get("folder")
        if folder and parameters.get("incremental",True): index_folder(folder)
        rows=search(str(parameters.get("query","")),20)
        return json_result("done","file_index_search",count=len(rows),results=rows)
    except Exception as exc:return json_result("failed","file_index_search",reason=str(exc))
