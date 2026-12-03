from plugins._lviii_helper import payload,json_result
PLUGIN=payload("bluetooth_devices","Report Bluetooth devices without performing hidden connections.",{"action":{"type":"STRING","enum":["list","status"]},"device":{"type":"STRING"}} ,["action"])
def run(parameters,player=None,session_memory=None):
    return json_result("done","bluetooth_devices",status="unverified",reason="Bluetooth is platform and permission dependent; no pair or connect was performed")
