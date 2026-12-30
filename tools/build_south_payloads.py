#!/usr/bin/env python3
"""Build Xiaomi Pad 6 (pipa) ADT, payload, and fastboot boot images (zero WSL)."""
import argparse
import os
import shutil
import subprocess
import sys


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MKADT = os.path.join(REPO_ROOT, "tools", "mkadt.py")
MKPAYLOAD = os.path.join(REPO_ROOT, "tools", "mkpayload.py")
MKBOOTIMG = os.path.join(REPO_ROOT, "tools", "mkbootimg.py")
WIFI_MAC = "cc:42:10:b1:a0:a0"

FIRSTBOOT_CMDLINE_TEMPLATE = (
    "debug=0xc serial=3 cpumask=0xf1 keepsyms=1 -noprogress rd=ufsroot0 "
    "unentitled_ios_sim_launch=1 wdt=-1 ufsrw=1 rootrw=1 launchd_unsecure_cache=1 "
    "ufslogsecs=1 sweetfb_hz=60 sweetfb_fit=0 sweetfb_noconsole=1 sweetfb_stats=0 "
    "sweetwifi=12 sweetbt=6 sweetsample=- "
    "sweetnull=backboardd,SpringBoard,bluetoothd,BlueTool,mediaserverd "
    "sweetinject=/usr/local/lib/libsweet-bt.dylib:bluetoothd,BlueTool "
    "sweettouch=1 sweettouchtlmm=0x0f500000 sweettouchrst=33 sweettouchirq=39 "
    "sweettouchbuf=0x125800 sweettouchdelay=0 {fw_arg}"
)

CMDLINE_TEMPLATE = (
    "debug=0xc serial=3 cpumask=0xf1 keepsyms=1 -noprogress rd=ufsroot0 "
    "unentitled_ios_sim_launch=1 wdt=-1 ufsrw=1 rootrw=1 launchd_unsecure_cache=1 "
    "ufslogsecs=1 sweetfb_hz=60 sweetfb_fit=0 sweetfb_noconsole=1 sweetfb_stats=0 "
    "sweetwifi=12 sweetbt=6 sweetgpu=21 sweetgpudelay=1 sweetgpukeep=1 sweetgpulevel=6 sweetmtl=2 "
    "sweetsample=- sweetnull=backboardd,SpringBoard,bluetoothd,BlueTool,mediaserverd "
    "sweetinject=/usr/local/lib/libsweet-bt.dylib:bluetoothd,BlueTool "
    "sweettouch=1 sweettouchtlmm=0x0f500000 sweettouchrst=33 sweettouchirq=39 "
    "sweettouchbuf=0x125800 sweettouchdelay=0 {fw_arg}"
)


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


def build_adt(
    out_adt: str,
    touch_fw: str | None,
    ipad_mode: bool,
    firstboot: bool,
    reset_mg: bool,
    wallpapers: bool,
    wifi_fw: str,
    bt_fw: str,
    gpu_dir: str,
) -> None:
    os.makedirs(os.path.dirname(out_adt), exist_ok=True)
    scale = "2" if ipad_mode else "3"
    overlay = "pipa-firstboot.txt" if firstboot else "pipa-files.txt"
    aegir = "aegir-on.txt" if (wallpapers and not firstboot) else "aegir-off.txt"
    cmd = [
        sys.executable, MKADT, out_adt,
        "--highmem", "--width", "1800", "--height", "2880", "--scale", scale,
        "--files-from", os.path.join(REPO_ROOT, "tools", "root-files", overlay),
        "--files-from", os.path.join(REPO_ROOT, "tools", "root-files", aegir),
    ]
    if not firstboot:
        cmd += ["--files-from", os.path.join(REPO_ROOT, "tools", "root-files", "mtl2-on.txt")]
    if reset_mg:
        cmd += ["--files-from", os.path.join(REPO_ROOT, "tools", "root-files", "mgcache-reset.txt")]
    if touch_fw and os.path.exists(touch_fw):
        cmd += ["--touch-fw", touch_fw]
    if ipad_mode:
        cmd += ["--product-adt", os.path.join(REPO_ROOT, "research", "ipsw-x", "j98aap.adt")]
    if os.path.isdir(wifi_fw):
        cmd += ["--wifi-fw", wifi_fw, "--wifi-mac", WIFI_MAC]
    if os.path.isdir(bt_fw):
        cmd += ["--bt-fw", bt_fw]
    if not firstboot and os.path.exists(os.path.join(gpu_dir, "a650_gmu.bin")):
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


def ensure_kernel_with_dtb(out_dir: str) -> str:
    k_dtb = os.path.join(out_dir, "kernel_with_dtb")
    if os.path.exists(k_dtb):
        return k_dtb
    img_gz = os.path.join(out_dir, "Image.gz")
    dtb = os.path.join(REPO_ROOT, "dtb", "boot_unpacked", "dtb")
    if os.path.exists(img_gz) and os.path.exists(dtb):
        with open(k_dtb, "wb") as dst:
            dst.write(open(img_gz, "rb").read())
            dst.write(open(dtb, "rb").read())
        print(f"Created {k_dtb} from Image.gz + stock dtb ({os.path.getsize(k_dtb)} bytes)")
        return k_dtb
    sys.exit(
        f"ERROR: missing {k_dtb} (and could not build it from {img_gz} + {dtb}). "
        "Download the pipa-shim CI artifact (Image.gz) and place stock dtb at dtb/boot_unpacked/dtb."
    )


def run_mkbootimg(pl_name: str, img_name: str) -> None:
    out_dir = os.path.join(REPO_ROOT, "shim", "out")
    k_dtb = ensure_kernel_with_dtb(out_dir)
    cmd = [
        sys.executable, MKBOOTIMG,
        "--header_version", "1",
        "--kernel", k_dtb,
        "--ramdisk", os.path.join(out_dir, pl_name),
        "--base", "0x10000000",
        "--kernel_offset", "0x0",
        "--ramdisk_offset", "0x02000000",
        "--tags_offset", "0x00000100",
        "--pagesize", "2048",
        "--os_version", "17.0.0",
        "--os_patch_level", "2035-06",
        "-o", os.path.join(out_dir, img_name),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        print("ERROR mkbootimg.py:", res.stderr)
        sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description="Build pipa payloads and fastboot boot images")
    parser.add_argument("--ipad", action="store_true", help="Build iPadOS tablet mode (2x scale, j98aap.adt)")
    parser.add_argument("--firstboot", action="store_true", help="Minimal software-UI first-boot image (pipa-firstboot.txt, no GPU/userland/audio needed)")
    parser.add_argument("--reset-mg", action="store_true", help="Clear MobileGestalt cache once (use when switching iOS <-> iPadOS)")
    parser.add_argument("--wallpapers", action="store_true", help="Re-enable AegirPoster live wallpaper extension (uses aegir-on.txt instead of aegir-off.txt)")
    parser.add_argument("--kernel", default=None, help="Path to compiled XNU Mach-O kernel")
    args = parser.parse_args()

    kernel = find_kernel(args.kernel)
    tag = "firstboot" if args.firstboot else ("ipados" if args.ipad else "quiet")
    out_dir = os.path.join(REPO_ROOT, "shim", "out")
    adt_csot = os.path.join(out_dir, f"pipa-{tag}.adt")
    adt_tm = os.path.join(out_dir, f"pipa-{tag}-tm.adt")
    touch_csot = os.path.join(REPO_ROOT, "research", "pipa-fw", "novatek_nt36532_m82_fw_csot.bin")
    touch_tm = os.path.join(REPO_ROOT, "research", "pipa-fw", "novatek_nt36532_m82_fw_tm.bin")
    wifi_fw = os.path.join(REPO_ROOT, "research", "pipa-wifi")
    bt_fw = os.path.join(REPO_ROOT, "research", "pipa-bt")
    gpu_dir = os.path.join(REPO_ROOT, "research", "pipa-gpu")

    has_csot = os.path.exists(touch_csot)
    has_tm = os.path.exists(touch_tm)
    print(f"Using kernel: {kernel}")

    prefix = "firstboot" if args.firstboot else ("ipados" if args.ipad else "clean")
    template = FIRSTBOOT_CMDLINE_TEMPLATE if args.firstboot else CMDLINE_TEMPLATE
    variants: list[tuple[str, str, str, str]] = []

    if has_csot:
        build_adt(adt_csot, touch_csot, args.ipad, args.firstboot, args.reset_mg, args.wallpapers, wifi_fw, bt_fw, gpu_dir)
        variants.append((f"payload-{prefix}-nofw.bin", f"pipa-{prefix}-nofw.img", adt_csot, "sweettouchfw=0"))
        variants.append((f"payload-{prefix}-csot.bin", f"pipa-{prefix}-csot.img", adt_csot, "sweettouchfw=1"))
    if has_tm:
        build_adt(adt_tm, touch_tm, args.ipad, args.firstboot, args.reset_mg, args.wallpapers, wifi_fw, bt_fw, gpu_dir)
        if not has_csot:
            variants.append((f"payload-{prefix}-nofw.bin", f"pipa-{prefix}-nofw.img", adt_tm, "sweettouchfw=0"))
        variants.append((f"payload-{prefix}-tm.bin", f"pipa-{prefix}-tm.img", adt_tm, "sweettouchfw=1"))
    if not has_csot and not has_tm:
        print("Warning: no NT36532 touch firmware found in research/pipa-fw/; building nofw image only.")
        build_adt(adt_csot, None, args.ipad, args.firstboot, args.reset_mg, args.wallpapers, wifi_fw, bt_fw, gpu_dir)
        variants.append((f"payload-{prefix}-nofw.bin", f"pipa-{prefix}-nofw.img", adt_csot, "sweettouchfw=0"))

    for pl_name, img_name, adt, fw_arg in variants:
        pl_path = os.path.join(out_dir, pl_name)
        img_path = os.path.join(out_dir, img_name)
        cmdline = template.format(fw_arg=fw_arg)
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

        print(f"Building {img_name} via pure-Python mkbootimg.py...")
        run_mkbootimg(pl_name, img_name)
        print(f"Successfully generated {img_name}: {os.path.getsize(img_path)} bytes")

    boot_img = f"pipa-{prefix}-boot.img"
    default_img = f"pipa-{prefix}-csot.img" if (args.firstboot and has_csot) else f"pipa-{prefix}-nofw.img"
    shutil.copyfile(
        os.path.join(out_dir, default_img),
        os.path.join(out_dir, boot_img),
    )
    print(f"Updated {boot_img} from {default_img}.")
    print("\nALL BOOT IMAGES SUCCESSFULLY BUILT!")


if __name__ == "__main__":
    main()
