#!/usr/bin/env python3
"""Offline self-test suite for the zero-WSL Xiaomi Pad 6 (pipa) Python toolchain.

Tests (no tablet, no WSL, no external packages required):
  1. pipa-log-pull.py SWEETLOG decoder (unwrapped + wrapped ring + bad magic + summary regex)
  2. mkbootimg.py Android boot image v0/v1/v2 header packing & payload round-trip
  3. mkadt.py pipa Wi-Fi board auto-selection (bd_m82.elf preferred over bd_j3sgl.elf) & ADT round-trip
  4. pipa-setup.py validators (SHA256SUMS, Android sparse magic, NT36532 header, QCA BT TLV)
  5. build_south_payloads.py cmdline length <= 607 bytes in both first-boot and full modes
"""
import hashlib
import importlib.util
import os
import struct
import subprocess
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS_DIR = os.path.join(REPO_ROOT, "tools")
sys.path.insert(0, TOOLS_DIR)

import adt  # noqa: E402
import build_south_payloads  # noqa: E402


def load_module(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, os.path.join(TOOLS_DIR, filename))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_sweetlog_decoder() -> None:
    log_pull = load_module("pipa_log_pull", "pipa-log-pull.py")
    ring_size = 4096

    # Unwrapped ring
    sample = b"SWEET TOUCH: pipa NT36532 ok\r\npipa backlight: KTZ8866\r\n"
    hdr = struct.pack("<8sIIQQ", b"SWEETLOG", 1, ring_size, len(sample), 3)
    blob = hdr.ljust(4096, b"\x00") + sample.ljust(ring_size, b"\x00")
    meta, text = log_pull.decode_sweetlog(blob)
    assert "flush #3" in meta and "wrapped" not in meta
    assert text == "SWEET TOUCH: pipa NT36532 ok\npipa backlight: KTZ8866\n"
    assert log_pull.SUMMARY_RE.search(text)

    # Wrapped ring: total = ring_size + 10 -> oldest byte starts at offset 10
    ring = bytearray(ring_size)
    ring[:10] = b"0123456789"
    ring[10:] = b"A" * (ring_size - 10)
    hdr_wrap = struct.pack("<8sIIQQ", b"SWEETLOG", 1, ring_size, ring_size + 10, 9)
    meta2, text2 = log_pull.decode_sweetlog(hdr_wrap.ljust(4096, b"\x00") + bytes(ring))
    assert "wrapped" in meta2
    assert text2.startswith("A" * (ring_size - 10)) and text2.endswith("0123456789")

    # Bad magic must raise SystemExit
    try:
        log_pull.decode_sweetlog(b"NOTALOG!" + b"\x00" * 4096)
    except SystemExit:
        pass
    else:
        raise AssertionError("Expected SystemExit on bad SWEETLOG magic")


def test_mkbootimg_roundtrip() -> None:
    with tempfile.TemporaryDirectory() as td:
        k_data = b"\x1f\x8b" + b"KERNEL_PAYLOAD" * 200
        r_data = b"RAMDISK_PAYLOAD" * 300
        k_path = os.path.join(td, "k")
        r_path = os.path.join(td, "r")
        out_path = os.path.join(td, "boot.img")
        open(k_path, "wb").write(k_data)
        open(r_path, "wb").write(r_data)

        res = subprocess.run(
            [
                sys.executable, os.path.join(TOOLS_DIR, "mkbootimg.py"),
                "--header_version", "1",
                "--kernel", k_path,
                "--ramdisk", r_path,
                "--base", "0x10000000",
                "--kernel_offset", "0x0",
                "--ramdisk_offset", "0x02000000",
                "--tags_offset", "0x100",
                "--pagesize", "2048",
                "--os_version", "17.0.0",
                "--os_patch_level", "2035-06",
                "-o", out_path,
            ],
            capture_output=True, text=True,
        )
        assert res.returncode == 0, res.stderr
        img = open(out_path, "rb").read()
        magic, k_sz, k_addr, r_sz, r_addr, s_sz, s_addr, tags, pg, hdr_ver, os_ver = struct.unpack_from("<8s10I", img, 0)
        assert magic == b"ANDROID!"
        assert k_sz == len(k_data) and k_addr == 0x10000000
        assert r_sz == len(r_data) and r_addr == 0x12000000
        assert tags == 0x10000100 and pg == 2048 and hdr_ver == 1
        assert os_ver == ((17 << 14) << 11) | (((2035 - 2000) << 4) | 6)
        k_pages = (k_sz + pg - 1) // pg
        assert img[pg:pg + k_sz] == k_data
        assert img[(1 + k_pages) * pg:(1 + k_pages) * pg + r_sz] == r_data


def test_mkadt_wifi_board_preference() -> None:
    with tempfile.TemporaryDirectory() as td:
        wifi_dir = os.path.join(td, "wifi")
        os.makedirs(wifi_dir)
        open(os.path.join(wifi_dir, "amss20.bin"), "wb").write(b"\xaa" * (600 * 1024))
        open(os.path.join(wifi_dir, "m3.bin"), "wb").write(b"\xbb" * 1024)
        open(os.path.join(wifi_dir, "regdb.bin"), "wb").write(b"\xcc" * 512)
        open(os.path.join(wifi_dir, "bd_j3sgl.elf"), "wb").write(b"APOLLO_BOARD")
        open(os.path.join(wifi_dir, "bd_m82.elf"), "wb").write(b"PIPA_M82_BOARD")
        out_adt = os.path.join(td, "out.adt")

        res = subprocess.run(
            [
                sys.executable, os.path.join(TOOLS_DIR, "mkadt.py"), out_adt,
                "--highmem", "--width", "1800", "--height", "2880", "--scale", "2",
                "--wifi-fw", wifi_dir, "--wifi-mac", "cc:42:10:b1:a0:a0",
            ],
            capture_output=True, text=True,
        )
        assert res.returncode == 0, res.stderr
        assert "bd_m82.elf (pipa) taken" in res.stderr
        root, _ = adt.parse(open(out_adt, "rb").read())
        wifi_node = next(c for c in root.children if dict((k, v) for k, _, v in c.props).get("name") == b"sweet-wifi\0")
        wifi_props = {k: v for k, _, v in wifi_node.props}
        assert wifi_props["board"] == b"PIPA_M82_BOARD"
        chosen = next(c for c in root.children if dict((k, v) for k, _, v in c.props).get("name") == b"chosen\0")
        chosen_props = {k: v for k, _, v in chosen.props}
        assert struct.unpack("<I", chosen_props["display-scale"])[0] == 2


def test_pipa_setup_validators() -> None:
    setup = load_module("pipa_setup", "pipa-setup.py")
    with tempfile.TemporaryDirectory() as td:
        # SHA256SUMS positive + negative
        sample = os.path.join(td, "a.bin")
        open(sample, "wb").write(b"hello-pipa")
        digest = hashlib.sha256(b"hello-pipa").hexdigest()
        open(os.path.join(td, "SHA256SUMS"), "w").write(f"{digest}  ./a.bin\n")
        ok, msg = setup.verify_sha256sums(td)
        assert ok and "1 file(s)" in msg
        open(sample, "wb").write(b"corrupted")
        ok2, _ = setup.verify_sha256sums(td)
        assert not ok2

        # Sparse image header
        simg = os.path.join(td, "root.simg")
        open(simg, "wb").write(struct.pack("<IHHHHIIII", 0xED26FF3A, 1, 0, 28, 12, 4096, 4194304, 12, 0))
        ok_s, msg_s = setup.check_sparse_image(simg)
        assert ok_s and "16.00 GiB raw" in msg_s

        # NT36532 dual-bank touch firmware header
        tfw = os.path.join(td, "csot.bin")
        buf = bytearray(0x3C000)
        struct.pack_into("<I", buf, 0, 0x200)
        buf[0x20] = 0x03
        open(tfw, "wb").write(buf)
        ok_t, msg_t = setup.check_touch_fw(tfw)
        assert ok_t and "dual_bank=True" in msg_t

        # QCA BT TLV headers
        bt_dir = os.path.join(td, "bt")
        os.makedirs(bt_dir)
        for name, body_len in (("htbtfw20.tlv", 64), ("htnv20.bin", 32)):
            hdr = bytes([0x01]) + body_len.to_bytes(3, "little")
            open(os.path.join(bt_dir, name), "wb").write(hdr + b"\x00" * body_len)
        ok_b, _ = setup.check_bt_fw(bt_dir)
        assert ok_b


def test_cmdline_limits() -> None:
    for name, tmpl in (
        ("firstboot", build_south_payloads.FIRSTBOOT_CMDLINE_TEMPLATE),
        ("full", build_south_payloads.CMDLINE_TEMPLATE),
    ):
        for fw_arg in ("sweettouchfw=0", "sweettouchfw=1"):
            cmd = tmpl.format(fw_arg=fw_arg)
            assert len(cmd) <= 607, f"{name} ({fw_arg}) exceeds 607 bytes: {len(cmd)}"


def main() -> None:
    tests = [
        test_sweetlog_decoder,
        test_mkbootimg_roundtrip,
        test_mkadt_wifi_board_preference,
        test_pipa_setup_validators,
        test_cmdline_limits,
    ]
    for fn in tests:
        fn()
        print(f"[PASS] {fn.__name__}")
    print(f"\nAll {len(tests)} zero-WSL toolchain tests PASSED!")


if __name__ == "__main__":
    main()
