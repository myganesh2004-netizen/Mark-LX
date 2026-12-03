from plugins._lviii_helper import payload,json_result
import socket,subprocess,platform
PLUGIN=payload("network_tools","Read-only network diagnostics: ping, DNS, Wi-Fi status and listening ports.",{"action":{"type":"STRING","enum":["ping","dns","ports","wifi"]},"host":{"type":"STRING"}} ,["action"])
def run(parameters,player=None,session_memory=None):
    try:
        action=parameters.get("action","ping"); host=parameters.get("host","1.1.1.1")
        if action=="dns": return json_result("done","network_tools",addresses=socket.gethostbyname_ex(host)[2])
        if action=="ping":
            flag="-n" if platform.system()=="Windows" else "-c"; r=subprocess.run(["ping",flag,"1",host],shell=False,capture_output=True,text=True,timeout=10)
            return json_result("done" if r.returncode==0 else "failed","network_tools",reason=r.stderr[:500] if r.returncode else "host unreachable",output=r.stdout[:1000])
        if action=="ports":
            import psutil
            ports=[{"port":c.laddr.port,"address":c.laddr.ip,"status":c.status} for c in psutil.net_connections(kind="inet") if c.status=="LISTEN"][:100]
            return json_result("done","network_tools",ports=ports)
        r=subprocess.run(["netsh","wlan","show","interfaces"],shell=False,capture_output=True,text=True,timeout=10) if platform.system()=="Windows" else subprocess.run(["iw","dev"],shell=False,capture_output=True,text=True,timeout=10)
        return json_result("done","network_tools",output=r.stdout[:4000])
    except Exception as exc:return json_result("failed","network_tools",reason=str(exc))
