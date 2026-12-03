from plugins._lviii_helper import payload,json_result,approval
import json
from pathlib import Path
import sys
base=Path(sys.executable).parent if getattr(sys,"frozen",False) else Path(__file__).resolve().parent.parent
PLUGIN=payload("mcp_client","List MCP servers or invoke an approved MCP tool.",{"action":{"type":"STRING","enum":["list","call"]},"server":{"type":"STRING"},"tool":{"type":"STRING"},"arguments":{"type":"OBJECT"}} ,["action"])
def run(parameters,player=None,session_memory=None):
    path=base/"config"/"mcp.json"
    if not path.exists():return json_result("done","mcp_client",servers=[],reason="config/mcp.json is not configured")
    try:
        cfg=json.loads(path.read_text(encoding="utf-8"))
        if parameters.get("action","list")=="list":return json_result("done","mcp_client",servers=list(cfg.keys()) if isinstance(cfg,dict) else [])
        if not approval("mcp_client","external_send","Invoke a tool on a configured MCP server",player):return json_result("failed","mcp_client",reason="approval denied")
        return json_result("failed","mcp_client",reason="MCP runtime dispatch is not connected")
    except Exception as exc:return json_result("failed","mcp_client",reason=str(exc))
