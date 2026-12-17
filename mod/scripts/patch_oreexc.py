#!/usr/bin/env python3
"""Extend the Terraria base patch with the embedded OreExcavation loader.

Reuses the PairIP + Play meta-data patches from patch_terraria_base.py and
adds one smali change to UnityPlayerActivity.onCreate: load the native
oreexc library (veinminer hook, see veinminer/oreexc.cpp) and hand it a log
path via the OreexcBootstrap helper class shipped as classes2.dex.

Usage:
  python3 patch_oreexc.py <base.apk> <out.apk> [--apktool-jar <path>]

Only classes.dex + AndroidManifest.xml come from the apktool rebuild;
everything else in the base APK stays byte-for-byte original. The caller
adds classes2.dex to the output APK and lib/arm64-v8a/liboreexc.so to the
arm64 config split (see zip_with_extra_entries).
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import patch_terraria_base as ptb  # noqa: E402

ACTIVITY_REL = "com/unity3d/player/UnityPlayerActivity.smali"

SNIPPET = """    :oreexc_try_start
    const-string v0, "oreexc"
    invoke-static {v0}, Ljava/lang/System;->loadLibrary(Ljava/lang/String;)V
    invoke-static {p0}, Lcom/oreexc/OreexcBootstrap;->init(Landroid/content/Context;)V
    :oreexc_try_end
    goto :oreexc_after
    :oreexc_catch
    move-exception v0
    :oreexc_after
"""

CATCH_LINE = "    .catch Ljava/lang/Throwable; {:oreexc_try_start .. :oreexc_try_end} :oreexc_catch\n"

ONCREATE_RE = re.compile(
    r"(\.method protected onCreate\(Landroid/os/Bundle;\)V\n\s+\.locals \d+\n)")


def patch_activity(text: str) -> str:
    m = ONCREATE_RE.search(text)
    if not m:
        raise SystemExit("UnityPlayerActivity.onCreate(Bundle) with .locals not found")
    if text.count(".method protected onCreate(Landroid/os/Bundle;)V") != 1:
        raise SystemExit("expected exactly one protected onCreate(Bundle)")
    text = text[:m.end()] + SNIPPET + text[m.end():]
    end = text.index(".end method", m.end())
    text = text[:end] + CATCH_LINE + text[end:]
    return text


def patch_base_apk(base_apk: Path, out_apk: Path, jar: str | None = None) -> None:
    work = Path(tempfile.mkdtemp(prefix="terraria-oreexc-"))
    try:
        decoded = work / "decoded"
        ptb.run(ptb.apktool_cmd(jar) + ["d", "-f", "-q", str(base_apk), "-o", str(decoded)])

        lic = ptb.find_smali(decoded, ptb.LICENSE_REL)
        lic.write_text(ptb.patch_license_client(lic.read_text(encoding="utf-8")),
                       encoding="utf-8")
        sig = ptb.find_smali(decoded, ptb.SIG_REL)
        sig.write_text(ptb.patch_signature_check(sig.read_text(encoding="utf-8")),
                       encoding="utf-8")
        startup = ptb.find_smali(decoded, ptb.STARTUP_REL)
        startup.write_text(ptb.patch_startup_launcher(startup.read_text(encoding="utf-8")),
                           encoding="utf-8")
        vmr = ptb.find_smali(decoded, ptb.VMRUNNER_REL)
        vmr.write_text(ptb.patch_vmrunner(vmr.read_text(encoding="utf-8")),
                       encoding="utf-8")
        act = ptb.find_smali(decoded, ACTIVITY_REL)
        act.write_text(patch_activity(act.read_text(encoding="utf-8")),
                       encoding="utf-8")

        manifest = decoded / "AndroidManifest.xml"
        new_text, removed = ptb.strip_play_metas(manifest.read_text(encoding="utf-8"))
        new_text = ptb.strip_pairip_application(new_text)
        manifest.write_text(new_text, encoding="utf-8")
        print(f"  manifest: removed Play meta-data {removed}")

        rebuilt = work / "base-rebuilt.apk"
        ptb.run(ptb.apktool_cmd(jar) + ["b", "-q", str(decoded), "-o", str(rebuilt)])

        with zipfile.ZipFile(rebuilt) as z:
            patched_dex = z.read(ptb.DEX_NAME)
            patched_manifest = z.read("AndroidManifest.xml")

        out_apk.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(base_apk) as zo, zipfile.ZipFile(
            out_apk, "w", allowZip64=True
        ) as zw:
            for info in zo.infolist():
                data = zo.read(info.filename)
                if info.filename == ptb.DEX_NAME:
                    data = patched_dex
                elif info.filename == "AndroidManifest.xml":
                    data = patched_manifest
                zw.writestr(info, data)
        print(f"wrote {out_apk}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def zip_with_extra_entries(src_apk: Path, out_apk: Path,
                           extras: dict[str, bytes]) -> None:
    """Copy an APK, adding/replacing the given entries (compress_type kept
    per original entry; new entries stored uncompressed so .so files in
    splits stay page-aligned friendly for loadLibrary)."""
    out_apk.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(src_apk) as zo, zipfile.ZipFile(
        out_apk, "w", allowZip64=True
    ) as zw:
        seen = set()
        for info in zo.infolist():
            seen.add(info.filename)
            data = extras.get(info.filename, zo.read(info.filename))
            zw.writestr(info, data)
        for name, data in extras.items():
            if name not in seen:
                zi = zipfile.ZipInfo(name)
                zi.compress_type = zipfile.ZIP_STORED
                zw.writestr(zi, data)
    print(f"wrote {out_apk} (+{sorted(extras)})")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("base_apk", type=Path)
    ap.add_argument("out_apk", type=Path)
    ap.add_argument("--apktool-jar", default=None)
    args = ap.parse_args()
    if not args.base_apk.is_file():
        raise SystemExit(f"base APK not found: {args.base_apk}")
    patch_base_apk(args.base_apk, args.out_apk, jar=args.apktool_jar)
    return 0


if __name__ == "__main__":
    sys.exit(main())
