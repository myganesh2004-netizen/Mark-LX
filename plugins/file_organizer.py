from plugins._lviii_helper import payload,json_result,approval
from pathlib import Path
from core.undo import push_undo
PLUGIN=payload("file_organizer","Preview or organize files into folders by extension.",{"folder":{"type":"STRING"},"dry_run":{"type":"BOOLEAN","default":True}})
def run(parameters,player=None,session_memory=None):
    try:
        folder=Path(parameters.get("folder","")).expanduser()
        if not folder.is_dir(): return json_result("failed","file_organizer",reason="folder does not exist")
        moves=[]
        for path in folder.iterdir():
            if path.is_file():
                bucket="Images" if path.suffix.lower() in (".png",".jpg",".jpeg",".gif") else "Documents" if path.suffix.lower() in (".pdf",".docx",".txt",".md") else "Other"
                moves.append((path,folder/bucket/path.name))
        if parameters.get("dry_run",True): return json_result("done","file_organizer",preview=True,count=len(moves),moves=[str(dst) for _,dst in moves[:50]])
        if not approval("file_organizer","reversible_write","Move listed files into organizer folders",player): return json_result("failed","file_organizer",reason="approval denied")
        completed=[]
        for src,dst in moves:
            dst.parent.mkdir(parents=True,exist_ok=True); src.replace(dst); completed.append((src,dst))
        def undo():
            for src,dst in completed:
                if dst.exists(): dst.replace(src)
            return "Restored organized files"
        push_undo("organize files",undo)
        return json_result("done","file_organizer",count=len(completed),preview=False)
    except Exception as exc:return json_result("failed","file_organizer",reason=str(exc))
