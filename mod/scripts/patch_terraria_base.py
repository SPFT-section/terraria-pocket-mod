#!/usr/bin/env python3
"""Patch the Terraria (505 Games, Unity/IL2CPP) base APK.

Goal: never require Google Play. Installed from an APKMirror-style bundle
(base + config splits via a split installer), the stock build hits the
PairIP wall because the installer/publisher signature is not Google Play.

Three dex patches, same proven shapes as earlier PairIP work:

1. ``LicenseClient.checkLicense`` -> ``return-void``
2. ``SignatureCheck.verifyIntegrity`` -> ``return-void``
   (stock code throws ``SignatureTamperedException`` for any re-sign;
   it is called from ``com.pairip.application.Application``)
3. ``SignatureCheck.verifySignatureMatches`` -> ``return true``

Plus the PairIP VM startup path is disabled (StartupLauncher.launch and
VMRunner.invoke stubbed, PairIP Application removed from the manifest),
because on this build the native VM program runs before the license
checks above and is what actually shows the Play Store wall.

Plus the Play-delivery meta-data is stripped from AndroidManifest.xml
(``com.android.vending.splits.required`` et al.), so the package manager
does not insist the splits come from Play.

Only ``classes.dex`` and ``AndroidManifest.xml`` are taken from the
apktool rebuild; every other entry of the original APK (all Unity
assets, metadata, resources) is copied byte-for-byte.

Usage: python3 patch_terraria_base.py <base.apk> <out.apk> [--apktool-jar <path>]
Requires apktool on PATH or --apktool-jar. Must run on x86_64 Linux:
apktool's bundled aapt2 is an x86_64 binary (SIGILL on arm64 hosts) —
GitHub Actions ubuntu runners are the intended environment.
"""
from __future__ import annotations

import argparse
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

DEX_NAME = "classes.dex"
LICENSE_REL = "com/pairip/licensecheck/LicenseClient.smali"
SIG_REL = "com/pairip/SignatureCheck.smali"
STARTUP_REL = "com/pairip/StartupLauncher.smali"
VMRUNNER_REL = "com/pairip/VMRunner.smali"

PLAY_META_NAMES = [
    "com.android.vending.splits.required",
    "com.android.vending.splits",
    "com.android.vending.derived.apk.id",
    "com.android.stamp.source",
    "com.android.stamp.type",
]


def _replace_method(text: str, pattern: str, replacement: str, label: str) -> str:
    patched, count = re.subn(pattern, replacement, text, flags=re.DOTALL)
    if count != 1:
        raise SystemExit(f"expected exactly one {label} method, found {count}")
    return patched


def patch_license_client(text: str) -> str:
    return _replace_method(
        text,
        r"\.method public static checkLicense\(Landroid/content/Context;\)V\n.*?\.end method",
        ".method public static checkLicense(Landroid/content/Context;)V\n"
        "    .locals 0\n"
        "    return-void\n"
        ".end method",
        "checkLicense",
    )


def patch_signature_check(text: str) -> str:
    text = _replace_method(
        text,
        r"\.method public static verifyIntegrity\(Landroid/content/Context;\)V\n.*?\.end method",
        ".method public static verifyIntegrity(Landroid/content/Context;)V\n"
        "    .locals 0\n"
        "    return-void\n"
        ".end method",
        "verifyIntegrity",
    )
    return _replace_method(
        text,
        r"\.method public static verifySignatureMatches\(Ljava/lang/String;\)Z\n.*?\.end method",
        ".method public static verifySignatureMatches(Ljava/lang/String;)Z\n"
        "    .locals 1\n"
        "    const/4 v0, 0x1\n"
        "    return v0\n"
        ".end method",
        "verifySignatureMatches",
    )


def patch_startup_launcher(text: str) -> str:
    """StartupLauncher.launch() runs the PairIP VM startup program
    (assets/rebPVNmgCw0wFmnT) from Application.<clinit>, before any of the
    license checks above. Stubbing it stops the native VM from ever
    starting; every caller discards invoke()'s result."""
    return _replace_method(
        text,
        r"\.method public static declared-synchronized launch\(\)V\n.*?\.end method",
        ".method public static launch()V\n"
        "    .locals 0\n"
        "    return-void\n"
        ".end method",
        "StartupLauncher.launch",
    )


def patch_vmrunner(text: str) -> str:
    """VMRunner.invoke() loads a VM bytecode asset and runs it in
    libpairipcore. All Java callers (StartupLauncher, VMRunner$1,
    Unity HFPStatus$1) discard the result, so returning null is safe
    and prevents any VM program (Play/signature checks) from running."""
    return _replace_method(
        text,
        r"\.method public static invoke\(Ljava/lang/String;\[Ljava/lang/Object;\)Ljava/lang/Object;\n.*?\.end method",
        ".method public static invoke(Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;\n"
        "    .locals 1\n"
        "    const/4 v0, 0x0\n"
        "    return-object v0\n"
        ".end method",
        "VMRunner.invoke",
    )


def strip_pairip_application(manifest_text: str) -> str:
    """Remove android:name="com.pairip.application.Application" so the
    PairIP Application wrapper (whose only job is PairIP init) is never
    instantiated; the platform default Application is used instead."""
    needle = ' android:name="com.pairip.application.Application"'
    count = manifest_text.count(needle)
    if count != 1:
        raise SystemExit(f"expected one PairIP application name, found {count}")
    return manifest_text.replace(needle, "")


def strip_play_metas(manifest_text: str) -> tuple[str, dict[str, int]]:
    removed: dict[str, int] = {}
    text = manifest_text
    for name in PLAY_META_NAMES:
        pattern = re.compile(
            r"<meta-data\b[^>]*android:name=\"" + re.escape(name) + r"\"[^>]*/>"
            r"|<meta-data\b[^>]*android:name=\"" + re.escape(name) + r"\"[^>]*>"
            r".*?</meta-data>",
            re.DOTALL,
        )
        text, count = pattern.subn("", text)
        removed[name] = count
    if removed["com.android.vending.splits.required"] != 1:
        raise SystemExit(
            "expected exactly one com.android.vending.splits.required "
            f"meta-data, found {removed['com.android.vending.splits.required']}")
    return text, removed


def apktool_cmd(jar: str | None) -> list[str]:
    if jar:
        return ["java", "-jar", jar]
    env = os.environ.get("APKTOOL")
    return shlex.split(env) if env else ["apktool"]


def run(cmd: list[str]) -> None:
    print("+ " + " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True)


def find_smali(root: Path, rel: str) -> Path:
    hits = sorted(root.glob(f"smali*/{rel}"))
    if len(hits) != 1:
        raise SystemExit(f"expected one {rel} under smali*/ in decoded APK, found {hits}")
    return hits[0]


def patch_base_apk(base_apk: Path, out_apk: Path, jar: str | None = None) -> None:
    work = Path(tempfile.mkdtemp(prefix="terraria-base-"))
    try:
        decoded = work / "decoded"
        run(apktool_cmd(jar) + ["d", "-f", "-q", str(base_apk), "-o", str(decoded)])

        lic = find_smali(decoded, LICENSE_REL)
        lic.write_text(patch_license_client(lic.read_text(encoding="utf-8")),
                       encoding="utf-8")
        sig = find_smali(decoded, SIG_REL)
        sig.write_text(patch_signature_check(sig.read_text(encoding="utf-8")),
                       encoding="utf-8")
        startup = find_smali(decoded, STARTUP_REL)
        startup.write_text(patch_startup_launcher(startup.read_text(encoding="utf-8")),
                           encoding="utf-8")
        vmr = find_smali(decoded, VMRUNNER_REL)
        vmr.write_text(patch_vmrunner(vmr.read_text(encoding="utf-8")),
                       encoding="utf-8")

        manifest = decoded / "AndroidManifest.xml"
        new_text, removed = strip_play_metas(manifest.read_text(encoding="utf-8"))
        new_text = strip_pairip_application(new_text)
        manifest.write_text(new_text, encoding="utf-8")
        print(f"  manifest: removed Play meta-data {removed}")

        rebuilt = work / "base-rebuilt.apk"
        run(apktool_cmd(jar) + ["b", "-q", str(decoded), "-o", str(rebuilt)])

        with zipfile.ZipFile(rebuilt) as z:
            patched_dex = z.read(DEX_NAME)
            patched_manifest = z.read("AndroidManifest.xml")

        out_apk.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(base_apk) as zo, zipfile.ZipFile(
            out_apk, "w", allowZip64=True
        ) as zw:
            for info in zo.infolist():
                data = zo.read(info.filename)
                if info.filename == DEX_NAME:
                    data = patched_dex
                elif info.filename == "AndroidManifest.xml":
                    data = patched_manifest
                zw.writestr(info, data)
        print(f"wrote {out_apk}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("base_apk", type=Path)
    ap.add_argument("out_apk", type=Path)
    ap.add_argument("--apktool-jar", default=None,
                    help="path to apktool.jar (overrides APKTOOL env / PATH)")
    args = ap.parse_args()
    if not args.base_apk.is_file():
        raise SystemExit(f"base APK not found: {args.base_apk}")
    patch_base_apk(args.base_apk, args.out_apk, jar=args.apktool_jar)
    return 0


if __name__ == "__main__":
    sys.exit(main())
