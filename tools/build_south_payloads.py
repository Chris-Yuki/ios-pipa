#!/usr/bin/env python3
"""Build Xiaomi Pad 6 (pipa) ADT, payload, and fastboot boot images."""
import argparse
import os
import platform
import shutil
import subprocess
import sys


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MKADT = os.path.join(REPO_ROOT, "tools", "mkadt.py")
MKPAYLOAD = os.path.join(REPO_ROOT, "tools", "mkpayload.py")
WIFI_MAC = "cc:42:10:b1:a0:a0"

CMDLINE_TEMPLATE = (
    "debug=0xc serial=3 cpumask=0xf1 keepsyms=1 -noprogress rd=ufsroot0 "
    "unentitled_ios_sim_launch=1 wdt=-1 ufsrw=1 rootrw=1 launchd_unsecure_cache=1 "
    "ufslogsecs=1 sweetfb_hz=60 sweetfb_fit=0 sweetfb_noconsole=1 sweetfb_stats=0 "
    "sweetwifi=12 sweetbt=6 sweetgpu=21 sweetgpukeep=1 sweetgpulevel=6 sweetmtl=2 "
    "sweetsample=- sweetnull=backboardd,SpringBoard,bluetoothd,BlueTool,mediaserverd,com.apple.WebKit,VTDecoderXPCServ "
    "sweetinject=/usr/local/lib/libsweet-bt.dylib:bluetoothd,BlueTool "
    "sweettouch=1 sweettouchtlmm=0x0f500000 sweettouchrst=33 sweettouchirq=39 "
    "sweettouchbuf=0x125800 sweettouchdelay=0 {fw_arg}"
)


def to_wsl_path(win_path: str) -> str:
    abs_path = os.path.abspath(win_path)
    drive, rest = os.path.splitdrive(abs_path)
    if drive:
        return f"/mnt/{drive[0].lower()}" + rest.replace("\\", "/")
    return abs_path.replace("\\", "/")


def find_kernel(explicit: str | None) -> str:
    if explicit:
        return os.path.abspath(explicit)
    candidates = [
        os.path.join(REPO_ROOT, "xnu", "out", "kernel.development.sweet"),
        os.path.join(REPO_ROOT, "xnu", "out", "kernel.development.pipa"),
        os.path.join(REPO_ROOT, "xnu", "out", "kernel.development.pipa.nop"),
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    sys.exit(
        "ERROR: no compiled XNU kernel found in xnu/out/ "
        "(tried kernel.development.sweet, kernel.development.pipa, kernel.development.pipa.nop). "
        "Pass --kernel PATH or download the xnu-kernel CI artifact first."
    )


def build_adt(out_adt: str, touch_fw: str, ipad_mode: bool, wifi_fw: str, bt_fw: str, gpu_dir: str) -> None:
    os.makedirs(os.path.dirname(out_adt), exist_ok=True)
    scale = "2" if ipad_mode else "3"
    cmd = [
        sys.executable, MKADT, out_adt,
        "--highmem", "--width", "1800", "--height", "2880", "--scale", scale,
        "--gic", "0x16a00000", "--touch-fw", touch_fw,
        "--files-from", os.path.join(REPO_ROOT, "tools", "root-files", "pipa-files.txt"),
        "--files-from", os.path.join(REPO_ROOT, "tools", "root-files", "aegir-off.txt"),
    ]
    if ipad_mode:
        cmd += ["--product-adt", os.path.join(REPO_ROOT, "research", "ipsw-x", "j98aap.adt")]
    if os.path.isdir(wifi_fw):
        cmd += ["--wifi-fw", wifi_fw, "--wifi-mac", WIFI_MAC]
    if os.path.isdir(bt_fw):
        cmd += ["--bt-fw", bt_fw]
    if os.path.exists(os.path.join(gpu_dir, "a650_gmu.bin")):
        cmd += [
            "--gmu-fw", os.path.join(gpu_dir, "a650_gmu.bin"),
            "--sqe-fw", os.path.join(gpu_dir, "a650_sqe.fw"),
            "--zap-mdt", os.path.join(gpu_dir, "a650_zap.mdt"),
            "--zap-seg", os.path.join(gpu_dir, "a650_zap.b02"),
        ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        print("ERROR mkadt:", res.stderr)
        sys.exit(1)
    if res.stderr.strip():
        print(res.stderr.strip())


def run_mkbootimg(pl_name: str, img_name: str, wsl_distro: str) -> None:
    shim_dir = os.path.join(REPO_ROOT, "shim")
    mkboot_args = [
        "mkbootimg", "--header_version", "1",
        "--kernel", "out/kernel_with_dtb",
        "--ramdisk", f"out/{pl_name}",
        "--base", "0x10000000",
        "--kernel_offset", "0x0",
        "--ramdisk_offset", "0x02000000",
        "--tags_offset", "0x00000100",
        "--pagesize", "2048",
        "--os_version", "17.0.0",
        "--os_patch_level", "2035-06",
        "-o", f"out/{img_name}",
    ]
    if shutil.which("mkbootimg"):
        res = subprocess.run(mkboot_args, cwd=shim_dir, capture_output=True, text=True)
    elif platform.system() == "Windows":
        wsl_shim = to_wsl_path(shim_dir)
        quoted = " ".join(mkboot_args)
        cmd = ["wsl"]
        if wsl_distro:
            cmd += ["-d", wsl_distro]
        cmd += ["bash", "-c", f"cd '{wsl_shim}' && {quoted}"]
        res = subprocess.run(cmd, capture_output=True, text=True)
    else:
        sys.exit("ERROR: mkbootimg not found in PATH")

    if res.returncode != 0:
        print("ERROR mkbootimg:", res.stderr)
        sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description="Build pipa payloads and fastboot boot images")
    parser.add_argument("--ipad", action="store_true", help="Build iPadOS tablet mode (2x scale, j98aap.adt)")
    parser.add_argument("--kernel", default=None, help="Path to compiled XNU Mach-O kernel")
    parser.add_argument("--wsl-distro", default="Ubuntu", help="WSL distro name on Windows (default: Ubuntu)")
    args = parser.parse_args()

    kernel = find_kernel(args.kernel)
    tag = "ipados" if args.ipad else "quiet"
    out_dir = os.path.join(REPO_ROOT, "shim", "out")
    adt_csot = os.path.join(out_dir, f"pipa-{tag}.adt")
    adt_tm = os.path.join(out_dir, f"pipa-{tag}-tm.adt")
    touch_csot = os.path.join(REPO_ROOT, "research", "pipa-fw", "novatek_nt36532_m82_fw_csot.bin")
    touch_tm = os.path.join(REPO_ROOT, "research", "pipa-fw", "novatek_nt36532_m82_fw_tm.bin")
    wifi_fw = os.path.join(REPO_ROOT, "research", "pipa-wifi")
    bt_fw = os.path.join(REPO_ROOT, "research", "pipa-bt")
    gpu_dir = os.path.join(REPO_ROOT, "research", "pipa-gpu")

    print(f"Using kernel: {kernel}")
    build_adt(adt_csot, touch_csot, args.ipad, wifi_fw, bt_fw, gpu_dir)
    build_adt(adt_tm, touch_tm, args.ipad, wifi_fw, bt_fw, gpu_dir)

    prefix = "ipados" if args.ipad else "clean"
    variants = [
        (f"payload-{prefix}-nofw.bin", f"pipa-{prefix}-nofw.img", adt_csot, "sweettouchfw=0"),
        (f"payload-{prefix}-csot.bin", f"pipa-{prefix}-csot.img", adt_csot, "sweettouchfw=1"),
        (f"payload-{prefix}-tm.bin",   f"pipa-{prefix}-tm.img",   adt_tm,   "sweettouchfw=1"),
    ]

    for pl_name, img_name, adt, fw_arg in variants:
        pl_path = os.path.join(out_dir, pl_name)
        img_path = os.path.join(out_dir, img_name)
        cmdline = CMDLINE_TEMPLATE.format(fw_arg=fw_arg)
        print(f"\n=== Building {pl_name} (length {len(cmdline)} / max 607) ===")
        assert len(cmdline) <= 607, f"Cmdline too long: {len(cmdline)}"

        res = subprocess.run(
            [sys.executable, MKPAYLOAD, kernel, adt, pl_path, "--cmdline", cmdline],
            capture_output=True, text=True,
        )
        if res.returncode != 0:
            print("ERROR mkpayload:", res.stderr)
            sys.exit(1)
        print("Payload built successfully:", os.path.getsize(pl_path), "bytes")

        print(f"Building {img_name}...")
        run_mkbootimg(pl_name, img_name, args.wsl_distro)
        print(f"Successfully generated {img_name}: {os.path.getsize(img_path)} bytes")

    boot_img = f"pipa-{prefix}-boot.img"
    shutil.copyfile(
        os.path.join(out_dir, f"pipa-{prefix}-nofw.img"),
        os.path.join(out_dir, boot_img),
    )
    print(f"Updated {boot_img} as well.")
    print("\nALL BOOT IMAGES SUCCESSFULLY BUILT!")


if __name__ == "__main__":
    main()
