from plugins._lviii_helper import payload,json_result
import sqlite3,time
from pathlib import Path
import sys
base=Path(sys.executable).parent if getattr(sys,"frozen",False) else Path(__file__).resolve().parent.parent
db=base/"memory"/"usage.sqlite3"
PLUGIN=payload("app_usage_tracker","Record app usage events and summarize local time.",{"action":{"type":"STRING","enum":["record","summary"]},"app":{"type":"STRING"},"seconds":{"type":"NUMBER"}} ,["action"])
def run(parameters,player=None,session_memory=None):
    db.parent.mkdir(parents=True,exist_ok=True)
    c=sqlite3.connect(db);c.execute("CREATE TABLE IF NOT EXISTS usage(time REAL,app TEXT,seconds REAL)")
    action=parameters.get("action","summary")
    if action=="record":
        c.execute("INSERT INTO usage(time,app,seconds) VALUES(?,?,?)",(time.time(),parameters.get("app","unknown"),float(parameters.get("seconds",0))))
        c.commit();c.close();return json_result("done","app_usage_tracker",recorded=True)
    rows=c.execute("SELECT app,SUM(seconds) FROM usage GROUP BY app ORDER BY SUM(seconds) DESC").fetchall();c.close()
    return json_result("done","app_usage_tracker",usage=[{"app":a,"seconds":r} for a,r in rows])
