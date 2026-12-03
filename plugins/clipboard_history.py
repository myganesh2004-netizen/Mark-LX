from plugins._lviii_helper import payload,json_result
import sqlite3,time,hashlib
from pathlib import Path
import sys
base=Path(sys.executable).parent if getattr(sys,"frozen",False) else Path(__file__).resolve().parent.parent
db=base/"memory"/"clipboard.sqlite3"
PLUGIN=payload("clipboard_history","Search or copy a local, size-limited clipboard history.",{"action":{"type":"STRING","enum":["save","search","paste"]},"text":{"type":"STRING"},"query":{"type":"STRING"}} ,["action"])
def _conn():
    db.parent.mkdir(parents=True,exist_ok=True); c=sqlite3.connect(db); c.execute("CREATE TABLE IF NOT EXISTS clips(id INTEGER PRIMARY KEY,time REAL,text TEXT)")
    return c
def run(parameters,player=None,session_memory=None):
    try:
        action=parameters.get("action","search")
        if action=="save":
            text=str(parameters.get("text","")).strip()
            if not text:return json_result("failed","clipboard_history",reason="text is empty")
            with _conn() as c:c.execute("INSERT INTO clips(time,text) VALUES(?,?)",(time.time(),text[:10000]))
            return json_result("done","clipboard_history",saved=True)
        if action=="paste":
            import pyperclip
            with _conn() as c:r=c.execute("SELECT text FROM clips ORDER BY id DESC LIMIT 1").fetchone()
            if not r:return json_result("failed","clipboard_history",reason="history is empty")
            pyperclip.copy(r[0]);return json_result("done","clipboard_history",copied=True)
        q=str(parameters.get("query","")).lower()
        with _conn() as c:rows=c.execute("SELECT id,time,text FROM clips WHERE lower(text) LIKE ? ORDER BY id DESC LIMIT 50",("%"+q+"%",)).fetchall()
        return json_result("done","clipboard_history",items=[{"id":r[0],"time":r[1],"text":r[2][:500]} for r in rows])
    except Exception as exc:return json_result("failed","clipboard_history",reason=str(exc))
