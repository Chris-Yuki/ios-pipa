#!/usr/bin/env python3
"""Pure-Python Android boot image (header v0 / v1 / v2) builder.

Matches AOSP mkbootimg binary layout for Windows / macOS / Linux with zero
external dependencies (no WSL required).
"""
import argparse
import hashlib
import os
import struct
import sys


BOOT_MAGIC = b"ANDROID!"
BOOT_NAME_SIZE = 16
BOOT_ARGS_SIZE = 512
BOOT_EXTRA_ARGS_SIZE = 1024
BOOT_V1_HEADER_SIZE = 1648
BOOT_V2_HEADER_SIZE = 1660


def parse_int(s: str) -> int:
    return int(s, 0)


def encode_os_version(os_version: str, os_patch_level: str) -> int:
    ver = 0
    if os_version:
        parts = [int(x) for x in os_version.split(".")]
        while len(parts) < 3:
            parts.append(0)
        a, b, c = parts[0], parts[1], parts[2]
        assert 0 <= a < 128 and 0 <= b < 128 and 0 <= c < 128
        ver = (a << 14) | (b << 7) | c
    lvl = 0
    if os_patch_level:
        y, m = [int(x) for x in os_patch_level.split("-")[:2]]
        assert 2000 <= y < 2128 and 1 <= m <= 12
        lvl = ((y - 2000) << 4) | m
    return (ver << 11) | lvl


def pad_to_page(data: bytes, page_size: int) -> bytes:
    rem = len(data) % page_size
    return data if rem == 0 else data + b"\x00" * (page_size - rem)


def build_boot_img(
    kernel: bytes,
    ramdisk: bytes,
    out_path: str,
    header_version: int = 1,
    base: int = 0x10000000,
    kernel_offset: int = 0x00008000,
    ramdisk_offset: int = 0x01000000,
    second_offset: int = 0x00F00000,
    tags_offset: int = 0x00000100,
    dtb_offset: int = 0x01F00000,
    pagesize: int = 2048,
    board: str = "",
    cmdline: str = "",
    os_version: str = "",
    os_patch_level: str = "",
    second: bytes = b"",
    recovery_dtbo: bytes = b"",
    dtb: bytes = b"",
) -> None:
    if header_version not in (0, 1, 2):
        sys.exit(f"ERROR: unsupported header_version {header_version} (expected 0, 1, or 2)")

    cmdline_bytes = cmdline.encode("ascii")
    if len(cmdline_bytes) >= BOOT_ARGS_SIZE + BOOT_EXTRA_ARGS_SIZE:
        sys.exit("ERROR: cmdline too long for Android boot header")
    args_main = cmdline_bytes[:BOOT_ARGS_SIZE - 1].ljust(BOOT_ARGS_SIZE, b"\x00")
    args_extra = cmdline_bytes[BOOT_ARGS_SIZE - 1:].ljust(BOOT_EXTRA_ARGS_SIZE, b"\x00")
    board_bytes = board.encode("ascii")[:BOOT_NAME_SIZE - 1].ljust(BOOT_NAME_SIZE, b"\x00")

    os_ver_word = encode_os_version(os_version, os_patch_level)

    k_addr = base + kernel_offset
    r_addr = base + ramdisk_offset
    s_addr = base + second_offset
    t_addr = base + tags_offset
    d_addr = base + dtb_offset

    sha = hashlib.sha1()
    for blob in (kernel, ramdisk, second):
        sha.update(blob)
        sha.update(struct.pack("<I", len(blob)))
    if header_version >= 1:
        sha.update(recovery_dtbo)
        sha.update(struct.pack("<I", len(recovery_dtbo)))
    if header_version >= 2:
        sha.update(dtb)
        sha.update(struct.pack("<I", len(dtb)))
    img_id = sha.digest().ljust(32, b"\x00")

    hdr = struct.pack(
        "<8s10I16s512s32s1024s",
        BOOT_MAGIC,
        len(kernel), k_addr,
        len(ramdisk), r_addr,
        len(second), s_addr,
        t_addr,
        pagesize,
        header_version,
        os_ver_word,
        board_bytes,
        args_main,
        img_id,
        args_extra,
    )
    assert len(hdr) == 1632

    if header_version >= 1:
        header_size = BOOT_V1_HEADER_SIZE if header_version == 1 else BOOT_V2_HEADER_SIZE
        dtbo_off = 0
        if recovery_dtbo:
            dtbo_off = (
                pagesize
                + len(pad_to_page(kernel, pagesize))
                + len(pad_to_page(ramdisk, pagesize))
                + len(pad_to_page(second, pagesize))
            )
        hdr += struct.pack("<IQI", len(recovery_dtbo), dtbo_off, header_size)
        assert len(hdr) == BOOT_V1_HEADER_SIZE

    if header_version >= 2:
        hdr += struct.pack("<IQ", len(dtb), d_addr)
        assert len(hdr) == BOOT_V2_HEADER_SIZE

    out = bytearray()
    out += pad_to_page(hdr, pagesize)
    if kernel:
        out += pad_to_page(kernel, pagesize)
    if ramdisk:
        out += pad_to_page(ramdisk, pagesize)
    if second:
        out += pad_to_page(second, pagesize)
    if header_version >= 1 and recovery_dtbo:
        out += pad_to_page(recovery_dtbo, pagesize)
    if header_version >= 2 and dtb:
        out += pad_to_page(dtb, pagesize)

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(out)


def main() -> None:
    p = argparse.ArgumentParser(description="Pure-Python Android boot.img v0/v1/v2 builder")
    p.add_argument("--header_version", type=int, default=1)
    p.add_argument("--kernel", required=True)
    p.add_argument("--ramdisk", default="")
    p.add_argument("--second", default="")
    p.add_argument("--recovery_dtbo", default="")
    p.add_argument("--dtb", default="")
    p.add_argument("--base", type=parse_int, default=0x10000000)
    p.add_argument("--kernel_offset", type=parse_int, default=0x00008000)
    p.add_argument("--ramdisk_offset", type=parse_int, default=0x01000000)
    p.add_argument("--second_offset", type=parse_int, default=0x00F00000)
    p.add_argument("--tags_offset", type=parse_int, default=0x00000100)
    p.add_argument("--dtb_offset", type=parse_int, default=0x01F00000)
    p.add_argument("--pagesize", type=parse_int, default=2048)
    p.add_argument("--board", default="")
    p.add_argument("--cmdline", default="")
    p.add_argument("--os_version", default="")
    p.add_argument("--os_patch_level", default="")
    p.add_argument("-o", "--output", required=True)
    a = p.parse_args()

    def read_opt(path: str) -> bytes:
        return open(path, "rb").read() if path else b""

    build_boot_img(
        kernel=read_opt(a.kernel),
        ramdisk=read_opt(a.ramdisk),
        out_path=a.output,
        header_version=a.header_version,
        base=a.base,
        kernel_offset=a.kernel_offset,
        ramdisk_offset=a.ramdisk_offset,
        second_offset=a.second_offset,
        tags_offset=a.tags_offset,
        dtb_offset=a.dtb_offset,
        pagesize=a.pagesize,
        board=a.board,
        cmdline=a.cmdline,
        os_version=a.os_version,
        os_patch_level=a.os_patch_level,
        second=read_opt(a.second),
        recovery_dtbo=read_opt(a.recovery_dtbo),
        dtb=read_opt(a.dtb),
    )


if __name__ == "__main__":
    main()
