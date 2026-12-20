"""One-shot ESP32 RAM handshake -> open WeChat. Does not write flash.

Put the ESP32 in download mode first. Supply its current COM port:
    python test_wechat_trigger.py COM4
"""
import subprocess
import sys
import time

import esptool


def adb(*args):
    return subprocess.run(["adb", *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", check=True,
                          timeout=20).stdout.strip()


def main():
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python test_wechat_trigger.py COM4")
    online = [line.split()[0] for line in adb("devices").splitlines()
              if len(line.split()) == 2 and line.split()[1] == "device"]
    if len(online) != 1:
        raise SystemExit("Expected one online Android device.")
    target = online[0]
    component = adb("-s", target, "shell", "cmd", "package", "resolve-activity",
                    "--brief", "-a", "android.intent.action.MAIN", "-c",
                    "android.intent.category.LAUNCHER", "com.tencent.mm").splitlines()[-1]
    if not component.startswith("com.tencent.mm/"):
        raise SystemExit("WeChat launcher not found.")

    chip = esptool.detect_chip(sys.argv[1], connect_mode="no-reset", connect_attempts=2)
    try:
        if chip.CHIP_NAME != "ESP32-S3":
            raise RuntimeError("Unexpected chip type.")
        if chip.secure_download_mode or chip.get_secure_boot_enabled():
            raise RuntimeError("Secure boot/download mode: skipping RAM test.")
        stub = esptool.run_stub(chip)
        if not stub.IS_STUB:
            raise RuntimeError("RAM test program did not start.")
        print("ESP32 RAM program acknowledged OHAI. Opening WeChat.", flush=True)
        result = adb("-s", target, "shell", "am", "start", "-n", component)
        print(result, flush=True)
        for _ in range(15):
            activities = adb("-s", target, "shell", "dumpsys", "activity", "activities")
            resumed = [line.strip() for line in activities.splitlines()
                       if "topResumedActivity" in line or "mResumedActivity" in line]
            if any("com.tencent.mm/" in line for line in resumed):
                print("WeChat is foreground.", flush=True)
                return
            time.sleep(1)
        raise RuntimeError("Launch requested, but foreground confirmation timed out.")
    finally:
        try:
            chip.hard_reset()
            print("Requested board reset to return to its flash application.", flush=True)
        except Exception as exc:
            print("Board reset could not be confirmed:", exc, flush=True)
        chip._port.close()


if __name__ == "__main__":
    main()
