#!/usr/bin/env python3
"""Pull and decode the persistent SWEET console log from userdata via recovery ADB (zero WSL).

Reads ONLY the last 1025 blocks (4 KiB each = 4,198,400 bytes) of the userdata
partition on a Xiaomi Pad 6 booted into OrangeFox recovery, decodes the
SWEETLOG ring buffer (XNU patch 0047), writes UTF-8 text to OUT.txt, and
prints a concise hardware/bring-up summary.

Usage:
  python tools/pipa-log-pull.py [OUT.txt] [--serial SERIAL] [--adb PATH] [--summary-only]
"""
import argparse
import os
import re
import shutil
import struct
import subprocess
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BLOCK_SIZE = 4096
TAIL_BLOCKS = 1025
SUMMARY_RE = re.compile(
    r"SWEET TOUCH|SWEET HID|pipa backlight|apollo backlight|SWEET BATTERY|"
    r"SWEET WIFI|THE DRIVER IS UP|SWEET BT|SweetGPU|SWEET GPU|SWEET MTL|"
    r"SweetAccelerator|SWEET FILES|panic|Debugger called|Failed to mount|"
    r"SpringBoard|backboardd|launchd|AMFI",
    re.IGNORECASE,
)


def find_adb(explicit: str | None) -> str:
    if explicit:
        return explicit
    candidates = [
        os.path.join(REPO_ROOT, "adb", "adb.exe"),
        os.path.join(REPO_ROOT, "adb", "adb"),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    found = shutil.which("adb")
    if found:
        return found
    sys.exit("ERROR: adb not found (checked ./adb/adb.exe, ./adb/adb, and PATH)")


def run_adb(adb: str, serial: str | None, args: list[str], binary: bool = False) -> bytes | str:
    cmd = [adb] + (["-s", serial] if serial else []) + args
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if res.returncode != 0:
        err = res.stderr.decode("utf-8", "replace").strip()
        sys.exit(f"ERROR running {' '.join(cmd)}: {err}")
    return res.stdout if binary else res.stdout.decode("utf-8", "replace").strip()


def decode_sweetlog(data: bytes) -> tuple[str, str]:
    if len(data) < 4096:
        sys.exit(f"ERROR: pulled only {len(data)} bytes (expected {BLOCK_SIZE * TAIL_BLOCKS})")
    magic, version, size, total, seq = struct.unpack_from("<8sIIQQ", data, 0)
    if magic != b"SWEETLOG":
        sys.exit(f"ERROR: no SWEETLOG header (got {magic!r}; log never flushed or wrong partition)")
    ring = data[4096:4096 + size]
    if total <= size:
        raw = ring[:total]
    else:
        start = total % size
        raw = ring[start:] + ring[:start]
    text = raw.decode("utf-8", "replace").replace("\r", "")
    wrapped = " (wrapped: oldest bytes lost)" if total > size else ""
    meta = f"# version {version}, ring {size}, total {total} bytes, flush #{seq}{wrapped}"
    return meta, text


def main() -> None:
    parser = argparse.ArgumentParser(description="Pull and decode SWEETLOG from pipa recovery via ADB (zero WSL)")
    parser.add_argument("out", nargs="?", default=os.path.join("logs", "pipa-boot.txt"), help="Output text log path")
    parser.add_argument("-s", "--serial", default=None, help="ADB device serial")
    parser.add_argument("--adb", default=None, help="Explicit path to adb / adb.exe")
    parser.add_argument("--keep-bin", action="store_true", help="Keep raw .bin ring dump alongside OUT.txt")
    parser.add_argument("--no-summary", action="store_true", help="Do not print bring-up summary lines")
    args = parser.parse_args()

    adb = find_adb(args.adb)
    dev_cmd = (
        "for d in /dev/block/by-name/userdata /dev/block/bootdevice/by-name/userdata; "
        "do [ -e $d ] && readlink -f $d && break; done"
    )
    dev = run_adb(adb, args.serial, ["shell", dev_cmd])
    if not dev:
        sys.exit("ERROR: userdata block device not found on connected recovery device")

    size_str = run_adb(adb, args.serial, ["shell", f"blockdev --getsize64 {dev}"])
    try:
        total_bytes = int(size_str.split()[0])
    except (ValueError, IndexError):
        sys.exit(f"ERROR: unexpected blockdev output: {size_str!r}")

    skip = total_bytes // BLOCK_SIZE - TAIL_BLOCKS
    if skip < 0:
        sys.exit(f"ERROR: userdata too small ({total_bytes} bytes)")

    raw = run_adb(
        adb,
        args.serial,
        ["exec-out", f"dd if={dev} bs={BLOCK_SIZE} skip={skip} count={TAIL_BLOCKS} 2>/dev/null"],
        binary=True,
    )
    assert isinstance(raw, bytes)
    print(f"{dev}: {total_bytes} bytes, read blocks {skip}.. ({len(raw)} bytes)", file=sys.stderr)

    out_dir = os.path.dirname(os.path.abspath(args.out))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    if args.keep_bin:
        with open(args.out + ".bin", "wb") as f:
            f.write(raw)

    meta, text = decode_sweetlog(raw)
    print(meta, file=sys.stderr)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    print(f"Saved decoded log to {args.out} ({len(text.splitlines())} lines)", file=sys.stderr)

    if not args.no_summary:
        matches = [line for line in text.splitlines() if SUMMARY_RE.search(line)]
        print(f"\n=== Bring-up summary ({len(matches)} matching lines, showing up to 80) ===", file=sys.stderr)
        for line in matches[:80]:
            print(line)


if __name__ == "__main__":
    main()
