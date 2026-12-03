from plugins._lviii_helper import payload,json_result,approval
import psutil,subprocess,sys
PLUGIN=payload("power_profiles","Report battery and power state; schedule shutdown with approval.",{"action":{"type":"STRING","enum":["battery","sleep","shutdown"]},"delay":{"type":"INTEGER","default":60}} ,["action"])
def run(parameters,player=None,session_memory=None):
    action=parameters.get("action","battery")
    if action=="battery":
        b=psutil.sensors_battery()
        return json_result("done","power_profiles",battery=None if b is None else {"percent":b.percent,"charging":b.power_plugged})
    if not approval("power_profiles","destructive","Change power state or shut down the computer",player):return json_result("failed","power_profiles",reason="approval denied")
    return json_result("failed","power_profiles",reason="power transition requires a platform helper")
