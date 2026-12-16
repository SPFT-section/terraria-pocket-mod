#!/usr/bin/env python3
"""Minimal zipalign replacement for Termux.

`apktool b` produces an APK whose stored entries are not guaranteed to be
aligned.  Android 11+ requires ``resources.arsc`` to be stored and 4-byte
aligned; Android 15+ additionally expects uncompressed native libraries to be
page aligned.  This script rewrites the ZIP, adding a 0xD935 padding extra
field so the data of every stored entry that needs alignment starts on the
right boundary, and forces ``resources.arsc`` to be stored.
"""
from __future__ import annotations

import argparse
import struct
import sys
import zipfile
from pathlib import Path

ALIGN_4 = 4
ALIGN_PAGE = 16384


def padded_extra(extra: bytes, header_offset: int, name_len: int, align: int) -> bytes:
    """Return ``extra`` plus a valid padding field so the entry data aligns."""
    data_offset = header_offset + 30 + name_len + len(extra)
    need = (-data_offset) % align
    if need == 0:
        return extra
    if need < 4:
        # A field header is 4 bytes, so grow by one alignment unit.
        need += align
    field = struct.pack("<HH", 0xD935, need - 4) + b"\x00" * (need - 4)
    return extra + field


def realign(src: Path, dst: Path) -> None:
    with zipfile.ZipFile(src) as zin:
        infos = zin.infolist()
        with zipfile.ZipFile(dst, "w", allowZip64=True) as zout:
            for info in infos:
                data = zin.read(info.filename)
                zi = zipfile.ZipInfo(info.filename, info.date_time)
                zi.compress_type = info.compress_type
                zi.external_attr = info.external_attr
                zi.create_system = info.create_system
                zi.comment = info.comment

                align = 0
                if info.filename == "resources.arsc":
                    zi.compress_type = zipfile.ZIP_STORED
                    align = ALIGN_4
                elif info.filename.endswith(".so") and info.compress_type == zipfile.ZIP_STORED:
                    align = ALIGN_PAGE

                extra = info.extra
                if align:
                    name_len = len(info.filename.encode("utf-8"))
                    extra = padded_extra(extra, zout.fp.tell(), name_len, align)
                zi.extra = extra
                zout.writestr(zi, data)


def check(path: Path) -> list[str]:
    """Report stored entries whose data offset is not aligned as required."""
    problems: list[str] = []
    with zipfile.ZipFile(path) as z:
        for info in z.infolist():
            align = 0
            if info.filename == "resources.arsc":
                align = ALIGN_4
                if info.compress_type != zipfile.ZIP_STORED:
                    problems.append(f"{info.filename}: not stored")
                    continue
            elif info.filename.endswith(".so") and info.compress_type == zipfile.ZIP_STORED:
                align = ALIGN_PAGE
            if not align:
                continue
            with open(path, "rb") as f:
                f.seek(info.header_offset)
                header = f.read(30)
                name_len, extra_len = struct.unpack_from("<HH", header, 26)
                data_offset = info.header_offset + 30 + name_len + extra_len
            if data_offset % align:
                problems.append(
                    f"{info.filename}: data at {data_offset}, not {align}-byte aligned"
                )
    return problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("input", type=Path)
    ap.add_argument("output", type=Path, nargs="?")
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()

    if args.check:
        problems = check(args.input)
        for p in problems:
            print("BAD", p)
        print("OK" if not problems else f"{len(problems)} problem(s)")
        return 1 if problems else 0

    if args.output is None:
        raise SystemExit("output is required unless --check is used")
    realign(args.input, args.output)
    problems = check(args.output)
    if problems:
        for p in problems:
            print("BAD", p, file=sys.stderr)
        return 1
    print(f"aligned {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
