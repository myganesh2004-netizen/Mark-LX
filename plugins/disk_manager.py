from plugins._lviii_helper import payload,json_result
import shutil,sys
PLUGIN=payload("disk_manager","Report drives, free space and optional cleanup previews.",{"action":{"type":"STRING","enum":["drives","largest","temp_preview"]},"folder":{"type":"STRING"}})
def run(parameters,player=None,session_memory=None):
    try:
        action=parameters.get("action","drives")
        if action=="drives":
            if sys.platform=="win32":
                import string
                drives=[f"{c}:\\" for c in string.ascii_uppercase if Path(f"{c}:\\").exists()] if False else []
            else: drives=["/"]
            data=[{"path":d,"free_gb":round(shutil.disk_usage(d).free/1024**3,1)} for d in drives or ["/"]]
            return json_result("done","disk_manager",drives=data)
        folder=parameters.get("folder","")
        if action=="largest" and folder:
            from pathlib import Path
            root=Path(folder)
            items=sorted(((p.stat().st_size,p) for p in root.rglob("*") if p.is_file()),reverse=True)[:20]
            return json_result("done","disk_manager",largest=[{"path":str(p),"size":s} for s,p in items])
        return json_result("done","disk_manager",preview="No cleanup was performed")
    except Exception as exc:return json_result("failed","disk_manager",reason=str(exc))
