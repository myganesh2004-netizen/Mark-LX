from plugins._lviii_helper import payload,json_result,approval
import subprocess,sys
from pathlib import Path
PLUGIN=payload("printer_scanner","List printers and print or scan with approval.",{"action":{"type":"STRING","enum":["list","print","scan"]},"file":{"type":"STRING"}} ,["action"])
def run(parameters,player=None,session_memory=None):
    action=parameters.get("action","list")
    if action=="list":
        if sys.platform=="win32":
            r=subprocess.run(["powershell","-NoProfile","-Command","Get-Printer | Select-Object Name,PrinterStatus | ConvertTo-Json"],shell=False,capture_output=True,text=True,timeout=20)
            return json_result("done","printer_scanner",output=r.stdout[:4000])
        r=subprocess.run(["lpstat","-p"],shell=False,capture_output=True,text=True,timeout=20)
        return json_result("done","printer_scanner",output=r.stdout[:4000])
    if not approval("printer_scanner","external_send","Print or scan a document",player):return json_result("failed","printer_scanner",reason="approval denied")
    return json_result("failed","printer_scanner",reason="printer/scanner hardware action is not available in this session")
