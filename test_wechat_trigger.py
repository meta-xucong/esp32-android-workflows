"""Legacy ESP32 RAM handshake only. No phone operations or flash writes.

Put the ESP32 in download mode first. Supply its current COM port:
    python test_wechat_trigger.py COM4
"""
import sys

import esptool


def main():
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python test_wechat_trigger.py COM4")
    chip = esptool.detect_chip(sys.argv[1], connect_mode="no-reset", connect_attempts=2)
    try:
        if chip.CHIP_NAME != "ESP32-S3":
            raise RuntimeError("Unexpected chip type.")
        if chip.secure_download_mode or chip.get_secure_boot_enabled():
            raise RuntimeError("Secure boot/download mode: skipping RAM test.")
        stub = esptool.run_stub(chip)
        if not stub.IS_STUB:
            raise RuntimeError("RAM test program did not start.")
        print("ESP32 RAM program acknowledged OHAI. No phone action.", flush=True)
    finally:
        try:
            chip.hard_reset()
            print("Requested board reset to return to its flash application.", flush=True)
        except Exception as exc:
            print("Board reset could not be confirmed:", exc, flush=True)
        chip._port.close()


if __name__ == "__main__":
    main()
