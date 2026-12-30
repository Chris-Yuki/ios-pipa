#!/usr/bin/env python3
"""Zero-WSL artifact downloader, zstd decompressor, and local workspace doctor for ios-pipa.

Downloads pinned GitHub Actions artifacts (without touching any directory outside
this repository), decompresses ios16-root.simg.zst, verifies SHA256SUMS and binary
headers, and checks all local gitignored device dumps required for fastboot boot.

Usage:
  python tools/pipa-setup.py                 # Check local workspace readiness (read-only)
  python tools/pipa-setup.py --all           # Download missing CI artifacts, decompress rootfs, and verify
  python tools/pipa-setup.py --download      # Download missing CI artifacts only
  python tools/pipa-setup.py --decompress    # Decompress research/ios-root/ios16-root.simg.zst
  python tools/pipa-setup.py --firstboot-only --all  # Only Stage-1 minimal first-boot artifacts
"""
import argparse
import hashlib
import os
import shutil
import struct
import subprocess
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import adt  # noqa: E402
import mkadt  # noqa: E402

# Pinned verified CI artifacts (see NOTES.md 2026-12-30 Handover).
ARTIFACTS = [
    {
        "key": "shim",
        "repo": "Chris-Yuki/ios-pipa",
        "run_id": "52560925272",
        "name": "pipa-shim",
        "dest": os.path.join("shim", "out"),
        "stage1": True,
        "marker": "Image.gz",
    },
    {
        "key": "bt",
        "repo": "Chris-Yuki/ios-pipa",
        "run_id": "52560314346",
        "name": "sweet-bt",
        "dest": "sweet-bt",
        "stage1": True,
        "marker": os.path.join("lib", "libsweet-bt.dylib"),
    },
    {
        "key": "ipsw-adt",
        "repo": "Chris-Yuki/ios-pipa",
        "run_id": "52572868783",
        "name": "pipa-ipsw-adt",
        "dest": os.path.join("research", "ipsw-x"),
        "stage1": True,
        "marker": "d22ap.adt",
    },
    {
        "key": "rootfs",
        "repo": "Chris-Yuki/ios-pipa",
        "run_id": "52572868783",
        "name": "pipa-ios16-rootfs",
        "dest": os.path.join("research", "ios-root"),
        "stage1": True,
        "marker": "ios16-root.simg.zst",
        "alt_marker": "ios16-root.simg",
    },
    {
        "key": "xnu",
        "repo": "Chris-Yuki/ios-pipa",
        "run_id": "52607871450",
        "name": "xnu-kernel",
        "dest": os.path.join("xnu", "out"),
        "stage1": True,
        "marker": "kernel.development.sweet",
    },
    {
        "key": "audio",
        "repo": "nishant713/ios-pipa",
        "run_id": "41685645808",
        "name": "sweet-audio",
        "dest": "sweet-audio",
        "stage1": False,
        "marker": os.path.join("HakiosAudio.driver", "HakiosAudio"),
    },
    {
        "key": "userland",
        "repo": "nishant713/ios-pipa",
        "run_id": "41685645759",
        "name": "sweet-userland",
        "dest": "sweet-userland",
        "stage1": False,
        "marker": os.path.join("lib", "libsweet-fix.dylib"),
    },
    {
        "key": "metal2",
        "repo": "nishant713/ios-pipa",
        "run_id": "41685645500",
        "name": "sweet-metal2",
        "dest": "sweet-metal2",
        "stage1": False,
        "marker": os.path.join("SweetMetal2.bundle", "HotMetal2"),
    },
]


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_sha256sums(folder: str) -> tuple[bool, str]:
    sums_path = os.path.join(folder, "SHA256SUMS")
    if not os.path.isfile(sums_path):
        return True, "no SHA256SUMS file"
    checked = 0
    with open(sums_path, "r", encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line:
                continue
            parts = line.split(None, 1)
            if len(parts) != 2:
                continue
            expected, rel = parts[0].lower(), parts[1].lstrip("*").strip()
            target = os.path.normpath(os.path.join(folder, rel))
            if not os.path.isfile(target):
                return False, f"missing {rel}"
            actual = sha256_file(target)
            if actual != expected:
                return False, f"checksum mismatch for {rel}"
            checked += 1
    return True, f"{checked} file(s) SHA-256 OK"


def download_artifacts(firstboot_only: bool, skip_rootfs: bool, force: bool) -> None:
    gh = shutil.which("gh")
    if not gh:
        sys.exit("ERROR: 'gh' (GitHub CLI) not found in PATH. Install GitHub CLI or download artifacts manually.")

    for art in ARTIFACTS:
        if firstboot_only and not art["stage1"]:
            continue
        if skip_rootfs and art["key"] == "rootfs":
            print(f"[SKIP] {art['name']} (--skip-rootfs)")
            continue
        dest = os.path.join(REPO_ROOT, art["dest"])
        marker = os.path.join(dest, art["marker"])
        alt_marker = os.path.join(dest, art["alt_marker"]) if "alt_marker" in art else None
        if not force and (os.path.isfile(marker) or (alt_marker and os.path.isfile(alt_marker))):
            ok, msg = verify_sha256sums(dest)
            if ok:
                print(f"[SKIP] {art['name']} already present in {art['dest']} ({msg})")
                continue
            print(f"[RETRY] {art['name']} failed verification ({msg}); re-downloading...")
        os.makedirs(dest, exist_ok=True)
        cmd = [
            gh, "run", "download", art["run_id"],
            "-R", art["repo"],
            "-n", art["name"],
            "-D", dest,
        ]
        print(f"[DL] {art['name']} (Run {art['run_id']} from {art['repo']}) -> {art['dest']}")
        res = subprocess.run(cmd)
        if res.returncode != 0:
            sys.exit(f"ERROR: failed to download {art['name']} (exit {res.returncode})")


def decompress_rootfs(force: bool) -> None:
    zst_path = os.path.join(REPO_ROOT, "research", "ios-root", "ios16-root.simg.zst")
    simg_path = os.path.join(REPO_ROOT, "research", "ios-root", "ios16-root.simg")
    if os.path.isfile(simg_path) and not force:
        print(f"[SKIP] {simg_path} already exists ({os.path.getsize(simg_path):,} bytes)")
        return
    if not os.path.isfile(zst_path):
        sys.exit(f"ERROR: {zst_path} not found. Run with --download first.")

    zstd = shutil.which("zstd")
    if zstd:
        print(f"[DECOMPRESS] zstd -d {zst_path} -> {simg_path}")
        res = subprocess.run([zstd, "-d", "-f", zst_path, "-o", simg_path])
        if res.returncode != 0:
            sys.exit(f"ERROR: zstd decompression failed (exit {res.returncode})")
        return

    try:
        import zstandard  # type: ignore
    except ImportError:
        sys.exit(
            "ERROR: neither 'zstd' CLI nor Python 'zstandard' package is available.\n"
            "On Windows, decompress research\\ios-root\\ios16-root.simg.zst with zstd.exe or 7-Zip-zstd."
        )

    print(f"[DECOMPRESS] Python zstandard: {zst_path} -> {simg_path}")
    dctx = zstandard.ZstdDecompressor()
    with open(zst_path, "rb") as src, open(simg_path, "wb") as dst:
        dctx.copy_stream(src, dst)


def check_sparse_image(path: str) -> tuple[bool, str]:
    if not os.path.isfile(path):
        return False, "missing"
    with open(path, "rb") as f:
        hdr = f.read(28)
    if len(hdr) < 28:
        return False, "file too small"
    magic, major, minor, _fhdr, _chdr, blk_sz, total_blks, total_chunks, _crc = struct.unpack("<IHHHHIIII", hdr)
    if magic != 0xED26FF3A:
        return False, f"bad Android sparse magic {magic:#x} (expected 0xed26ff3a)"
    unpacked_gib = (blk_sz * total_blks) / (1024 ** 3)
    file_gib = os.path.getsize(path) / (1024 ** 3)
    return True, f"sparse v{major}.{minor}, {file_gib:.2f} GiB on disk -> {unpacked_gib:.2f} GiB raw ({total_chunks} chunks)"


def check_kernel(path: str) -> tuple[bool, str]:
    if not os.path.isfile(path):
        return False, "missing"
    data = open(path, "rb").read()
    if len(data) < 64 or struct.unpack_from("<I", data, 0)[0] != 0xFEEDFACF:
        return False, "not a 64-bit Mach-O kernel"
    required = [
        (b"pipa NT36532", "0171-touch"),
        (b"KTZ8866 @ SE11", "0172-backlight"),
        (b"PM8150B FG-gen4", "0173-battery"),
        (b"THE DRIVER IS UP", "0128-ath11k"),
    ]
    missing = [label for needle, label in required if needle not in data]
    if missing:
        return False, f"Mach-O valid ({len(data):,} B), missing patches: {', '.join(missing)}"
    return True, f"Mach-O arm64 ({len(data):,} B), 0128+0171-0173 verified"


def check_touch_fw(path: str) -> tuple[bool, str]:
    if not os.path.isfile(path):
        return False, "missing"
    data = open(path, "rb").read()
    if len(data) < 0x200:
        return False, f"too small ({len(data)} B)"
    hdr_end = struct.unpack_from("<I", data, 0)[0]
    dual = bool(data[0x20] & 2)
    return True, f"{len(data):,} B, hdr_end={hdr_end:#x}, dual_bank={dual}"


def check_bt_fw(folder: str) -> tuple[bool, str]:
    if not os.path.isdir(folder):
        return False, "missing directory"
    lower = {n.lower(): n for n in os.listdir(folder)}
    for name, lo, hi in (("htbtfw20.tlv", 28, 512 * 1024), ("htnv20.bin", 16, 16 * 1024)):
        if name not in lower:
            return False, f"missing {name}"
        data = open(os.path.join(folder, lower[name]), "rb").read()
        if not (lo <= len(data) <= hi) or int.from_bytes(data[1:4], "little") != len(data) - 4:
            return False, f"invalid QCA TLV header in {name} ({len(data)} B)"
    return True, "htbtfw20.tlv + htnv20.bin TLV OK"


def check_wifi_fw(folder: str) -> tuple[bool, str]:
    if not os.path.isdir(folder):
        return False, "missing directory"
    lower = {n.lower(): n for n in os.listdir(folder)}
    have = []
    if "amss20.bin" in lower or "amss.bin" in lower:
        have.append("amss")
    else:
        return False, "missing amss20.bin/amss.bin"
    for name in ("m3.bin", "regdb.bin"):
        if name in lower:
            have.append(name)
    boards = [n for n in sorted(os.listdir(folder)) if n.lower().endswith(".elf") and (n.lower().startswith("bd_") or n.lower().startswith("bdwlan"))]
    if "bd_m82.elf" in [b.lower() for b in boards]:
        have.append("bd_m82.elf")
    elif boards:
        have.append(f"board={boards[0]}")
    else:
        return False, "missing bd_m82.elf (or board *.elf)"
    return True, ", ".join(have)


def check_gpu_fw(folder: str) -> tuple[bool, str]:
    if not os.path.isdir(folder):
        return False, "missing directory"
    req = ("a650_gmu.bin", "a650_sqe.fw", "a650_zap.mdt", "a650_zap.b02")
    missing = [n for n in req if not os.path.isfile(os.path.join(folder, n))]
    if missing:
        return False, f"missing {', '.join(missing)}"
    return True, "4/4 Adreno 650 firmware files present"


def check_dtb_and_shim() -> tuple[bool, str]:
    k_dtb = os.path.join(REPO_ROOT, "shim", "out", "kernel_with_dtb")
    img_gz = os.path.join(REPO_ROOT, "shim", "out", "Image.gz")
    dtb = os.path.join(REPO_ROOT, "dtb", "boot_unpacked", "dtb")
    if os.path.isfile(k_dtb):
        data = open(k_dtb, "rb").read()
        has_gz = data[:2] == b"\x1f\x8b"
        has_fdt = b"\xd0\x0d\xfe\xed" in data
        if has_gz and has_fdt:
            return True, f"shim/out/kernel_with_dtb ready ({len(data):,} B, gzip+FDT)"
        return False, f"shim/out/kernel_with_dtb invalid (gzip={has_gz}, fdt={has_fdt})"
    if os.path.isfile(img_gz) and os.path.isfile(dtb):
        fdt_ok = open(dtb, "rb").read(4) == b"\xd0\x0d\xfe\xed"
        if fdt_ok:
            return True, "Image.gz + dtb/boot_unpacked/dtb ready (build_south_payloads.py will concatenate)"
        return False, "dtb/boot_unpacked/dtb missing FDT magic 0xd00dfeed"
    missing = [p for p in ("shim/out/Image.gz", "dtb/boot_unpacked/dtb") if not os.path.isfile(os.path.join(REPO_ROOT, p))]
    return False, f"missing {', '.join(missing)}"


def check_tool(names: list[str], local_names: list[str]) -> tuple[bool, str]:
    for rel in local_names:
        p = os.path.join(REPO_ROOT, rel)
        if os.path.isfile(p):
            return True, rel
    for n in names:
        p = shutil.which(n)
        if p:
            return True, p
    return False, f"missing ({', '.join(local_names)} or PATH)"


def run_check(firstboot_only: bool) -> int:
    missing_stage1 = 0
    missing_stage2 = 0

    print("=== 1. CI Artifacts (gitignored) ===")
    for art in ARTIFACTS:
        if firstboot_only and not art["stage1"]:
            continue
        dest = os.path.join(REPO_ROOT, art["dest"])
        marker = os.path.join(dest, art["marker"])
        alt_marker = os.path.join(dest, art["alt_marker"]) if "alt_marker" in art else None
        present = os.path.isfile(marker) or (alt_marker is not None and os.path.isfile(alt_marker))
        if not present:
            tag = "MISSING" if art["stage1"] else "OPTIONAL"
            print(f"  [{tag:8s}] {art['name']:18s} -> {art['dest']} (run {art['run_id']} @ {art['repo']})")
            if art["stage1"]:
                missing_stage1 += 1
            else:
                missing_stage2 += 1
            continue
        ok, msg = verify_sha256sums(dest)
        extra = ""
        if ok and art["key"] == "xnu":
            ok, extra = check_kernel(marker)
        elif ok and art["key"] == "ipsw-adt":
            id1 = mkadt.product_identity(os.path.join(dest, "d22ap.adt"))
            id2 = mkadt.product_identity(os.path.join(dest, "j98aap.adt"))
            extra = f"d22ap={id1[0]}/{id1[1]}, j98aap={id2[0]}/{id2[1]}"
        elif ok and art["key"] == "rootfs":
            simg = os.path.join(dest, "ios16-root.simg")
            if os.path.isfile(simg):
                ok, extra = check_sparse_image(simg)
            else:
                ok, extra = False, "ios16-root.simg.zst present; run --decompress to unpack ios16-root.simg"
        status = "OK" if ok else "FAIL"
        detail = extra or msg
        print(f"  [{status:8s}] {art['name']:18s} -> {detail}")
        if not ok:
            if art["stage1"]:
                missing_stage1 += 1
            else:
                missing_stage2 += 1

    print("\n=== 2. Local Device Dumps & Tools (gitignored) ===")
    checks = [
        ("kernel+dtb", True, check_dtb_and_shim()),
        ("touch-csot", True, check_touch_fw(os.path.join(REPO_ROOT, "research", "pipa-fw", "novatek_nt36532_m82_fw_csot.bin"))),
        ("wifi-fw", True, check_wifi_fw(os.path.join(REPO_ROOT, "research", "pipa-wifi"))),
        ("bt-fw", True, check_bt_fw(os.path.join(REPO_ROOT, "research", "pipa-bt"))),
        ("gpu-fw", not firstboot_only, check_gpu_fw(os.path.join(REPO_ROOT, "research", "pipa-gpu"))),
        ("fastboot", True, check_tool(["fastboot"], [os.path.join("adb", "fastboot.exe"), os.path.join("adb", "fastboot")])),
        ("adb", True, check_tool(["adb"], [os.path.join("adb", "adb.exe"), os.path.join("adb", "adb")])),
    ]
    for label, required, (ok, detail) in checks:
        status = "OK" if ok else ("MISSING" if required else "OPTIONAL")
        print(f"  [{status:8s}] {label:18s} -> {detail}")
        if not ok:
            if required:
                missing_stage1 += 1
            else:
                missing_stage2 += 1

    print("\n=== Summary ===")
    if missing_stage1 == 0:
        print("Stage 1 (minimal first-boot): READY!")
        print("  python tools/build_south_payloads.py --firstboot")
        print("  adb/fastboot boot shim/out/pipa-firstboot-csot.img")
    else:
        print(f"Stage 1 (minimal first-boot): {missing_stage1} item(s) missing.")
    if not firstboot_only:
        if missing_stage1 == 0 and missing_stage2 == 0:
            print("Stage 2 (full Metal2 + Audio + iPadOS): READY!")
            print("  python tools/build_south_payloads.py --ipad --reset-mg")
            print("  adb/fastboot boot shim/out/pipa-ipados-csot.img")
        else:
            print(f"Stage 2 (full Metal2 + Audio + iPadOS): {missing_stage1 + missing_stage2} item(s) missing.")
    return 0 if missing_stage1 == 0 else 1


def main() -> None:
    parser = argparse.ArgumentParser(description="Zero-WSL artifact setup and workspace doctor for ios-pipa")
    parser.add_argument("--all", action="store_true", help="Download missing CI artifacts, decompress rootfs, and verify")
    parser.add_argument("--download", action="store_true", help="Download missing CI artifacts via gh CLI")
    parser.add_argument("--decompress", action="store_true", help="Decompress research/ios-root/ios16-root.simg.zst")
    parser.add_argument("--check", action="store_true", help="Verify checksums, binaries, and local dumps (default)")
    parser.add_argument("--firstboot-only", action="store_true", help="Only process Stage-1 first-boot items")
    parser.add_argument("--skip-rootfs", action="store_true", help="Skip downloading the 5.1 GiB rootfs archive")
    parser.add_argument("--force", action="store_true", help="Re-download / re-decompress even if files already exist")
    args = parser.parse_args()

    do_dl = args.all or args.download
    do_dec = args.all or args.decompress
    do_chk = args.all or args.check or (not do_dl and not do_dec)

    if do_dl:
        download_artifacts(args.firstboot_only, args.skip_rootfs, args.force)
    if do_dec:
        decompress_rootfs(args.force)
    if do_chk:
        sys.exit(run_check(args.firstboot_only))


if __name__ == "__main__":
    main()
