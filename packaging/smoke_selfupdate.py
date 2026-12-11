"""Windows CI: run the launcher's in-place update script on a copy of the built package.

  python packaging/smoke_selfupdate.py <old app dir> <new release zip>

Prepares data\\launcher-update the way "Update now" does (#58), runs apply-update.ps1
synchronously without restarting the launcher, and checks that the program files were
replaced while data\\ and extra files in rpcs3\\ were kept.
"""
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from gt6launcher import launcherupdate, rpcs3  # noqa: E402

app, zip_src = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
os.makedirs(os.path.join(app, "data", "savedata"), exist_ok=True)
open(os.path.join(app, "data", "savedata", "keep.txt"), "w").write("save")
open(os.path.join(app, "rpcs3", "keep.txt"), "w").write("user file")
open(os.path.join(app, "_internal", "stale.txt"), "w").write("old build")
work = os.path.join(app, "data", "launcher-update")
os.makedirs(work, exist_ok=True)
zip_path = os.path.join(work, launcherupdate.WINDOWS_ASSET)
shutil.copy2(zip_src, zip_path)

rpcs3._popen = lambda *a, **k: None   # we run the script ourselves below
sys.executable = os.path.join(app, "GT6-Launcher.exe")
script = launcherupdate._apply_windows(zip_path, lambda *a: None, restart=False)
subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script], check=True)

log = open(os.path.join(work, "update.log"), encoding="utf-8").read()
print(log)
checks = {
    "update log says done": "done" in log and "failed" not in log,
    "launcher exe present": os.path.isfile(os.path.join(app, "GT6-Launcher.exe")),
    "_internal replaced": not os.path.exists(os.path.join(app, "_internal", "stale.txt"))
                          and os.path.isdir(os.path.join(app, "_internal")),
    "_internal.old removed": not os.path.exists(os.path.join(app, "_internal.old")),
    "rpcs3.exe present": os.path.isfile(os.path.join(app, "rpcs3", "rpcs3.exe")),
    "extra rpcs3 file kept": os.path.isfile(os.path.join(app, "rpcs3", "keep.txt")),
    "data kept": open(os.path.join(app, "data", "savedata", "keep.txt")).read() == "save",
    "staging cleaned": not os.path.exists(os.path.join(work, "new")),
}
for k, ok in checks.items():
    print(("ok:   " if ok else "FAIL: ") + k)
sys.exit(0 if all(checks.values()) else 1)
