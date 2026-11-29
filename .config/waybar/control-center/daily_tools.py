import json
import os
import re
import subprocess
import sys
from functools import lru_cache
from time import monotonic


def run(*args):
    return subprocess.check_output(args, text=True, timeout=3,
                                   env={**os.environ, "LC_ALL": "C"}).strip()


def records(*args):
    try:
        return json.loads(run(*args))
    except (OSError, ValueError, subprocess.SubprocessError):
        return []


def power_devices():
    return _power_devices(int(monotonic() // 8))


@lru_cache(maxsize=1)
def _power_devices(_bucket):
    try:
        paths = run("upower", "-e").splitlines()
    except (OSError, subprocess.SubprocessError):
        return ()
    result = []
    states = {"charging": "充电中", "discharging": "使用电池", "fully-charged": "已充满",
              "pending-charge": "等待充电", "empty": "电量耗尽"}
    try:
        profile = run("powerprofilesctl", "get")
    except (OSError, subprocess.SubprocessError):
        profile = ""
    profile = {"balanced": "平衡", "performance": "性能", "power-saver": "省电"}.get(profile, profile)
    for path in paths:
        if path.endswith("/DisplayDevice") or "/line_power_" in path:
            continue
        try:
            details = dict(re.findall(r"^\s*([\w -]+):\s+(.+)$", run("upower", "-i", path), re.M))
        except (OSError, subprocess.SubprocessError):
            continue
        if details.get("present") == "no":
            continue
        percent = re.match(r"(\d+(?:\.\d+)?)%", details.get("percentage", ""))
        if not percent:
            continue
        name = details.get("model") or details.get("native-path") or "电池"
        state = states.get(details.get("state"), "")
        estimate = details.get("time to empty") or details.get("time to full") or ""
        result.append((name, round(float(percent[1])), state, estimate, profile))
    return tuple(result)


def usb_disks():
    response = records("lsblk", "--json", "--bytes", "--tree=PATH", "--output",
                       "PATH,TYPE,TRAN,RM,SIZE,LABEL,FSTYPE,MOUNTPOINTS,MODEL")
    if not isinstance(response, dict):
        return []
    return [disk for disk in response.get("blockdevices", [])
            if disk["type"] == "disk" and (disk["tran"] == "usb" or disk["rm"])]


def children(disk):
    yield disk
    for item in disk.get("children", []):
        yield from children(item)


def storage_action(command, path):
    subprocess.run(["udisksctl", command, "--block-device", path, "--no-user-interaction"],
                   check=True, text=True, capture_output=True, timeout=20)


def audio_state():
    return (records("pactl", "--format=json", "list", "sink-inputs"),
            records("pactl", "--format=json", "list", "sinks"))


def main():
    if sys.argv[1:] == ["usb-status"]:
        count = len(usb_disks())
        print(json.dumps({"text": "󰕓" if count else "",
                          "tooltip": f"{count} 个可移动存储设备" if count else ""}, ensure_ascii=False))
        return
    if sys.argv[1:] != ["storage"]:
        raise SystemExit(2)
    from daily_windows import DailyWindow
    raise SystemExit(DailyWindow().run(["dusk-daily"]))


if __name__ == "__main__":
    main()
