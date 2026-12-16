#!/usr/bin/env python3
"""Re-sign every split APK in an XAPK and rebuild the XAPK.

Changing assetPackInstallTime.apk invalidates its signature, so the base APK,
all config splits and the asset pack must be signed with the same key.  This
script creates a local debug keystore if needed, signs each split with
apksigner, verifies the result, updates manifest.json total_size, and writes a
new .xapk that keeps the original ZIP compression methods.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


def run(cmd: list[str]) -> None:
    print("+ " + " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True)


def ensure_keystore(path: Path, alias: str, storepass: str, keypass: str) -> None:
    if path.is_file():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    run(
        [
            "keytool",
            "-genkeypair",
            "-keystore",
            str(path),
            "-alias",
            alias,
            "-storepass",
            storepass,
            "-keypass",
            keypass,
            "-keyalg",
            "RSA",
            "-keysize",
            "2048",
            "-validity",
            "10000",
            "-dname",
            "CN=Terraria Pocket Mod,O=Local,C=TH",
        ]
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("xapk", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--keystore", type=Path, default=Path("mod/debug.keystore"))
    ap.add_argument("--alias", default="terraria")
    ap.add_argument("--storepass", default="terraria")
    ap.add_argument("--keypass", default="terraria")
    args = ap.parse_args()

    if not args.xapk.is_file():
        raise SystemExit(f"input XAPK not found: {args.xapk}")

    ensure_keystore(args.keystore, args.alias, args.storepass, args.keypass)

    work = Path(tempfile.mkdtemp(prefix="uploadlabs-sign-"))
    try:
        root = work / "x"
        root.mkdir()
        with zipfile.ZipFile(args.xapk) as z:
            z.extractall(root)

        signed_dir = work / "signed"
        signed_dir.mkdir()

        apks = sorted(p for p in root.iterdir() if p.suffix.lower() == ".apk")
        if not apks:
            raise SystemExit("no APK files found in XAPK")

        for apk in apks:
            out = signed_dir / apk.name
            run(
                [
                    "apksigner",
                    "sign",
                    "--ks",
                    str(args.keystore),
                    "--ks-key-alias",
                    args.alias,
                    "--ks-pass",
                    f"pass:{args.storepass}",
                    "--key-pass",
                    f"pass:{args.keypass}",
                    "--out",
                    str(out),
                    str(apk),
                ]
            )
            run(["apksigner", "verify", "--verbose", str(out)])
            align_check = Path(__file__).with_name("zipalign_py.py")
            run([sys.executable, str(align_check), "--check", str(out)])

        # Keep XAPK metadata consistent with the signed APK sizes.
        manifest_path = root / "manifest.json"
        if manifest_path.is_file():
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["total_size"] = sum(
                (signed_dir / apk.name).stat().st_size for apk in apks
            )
            manifest_path.write_text(
                json.dumps(manifest, ensure_ascii=False, indent=4) + "\n",
                encoding="utf-8",
            )

        args.out.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(args.xapk) as zin:
            infos = {info.filename: info for info in zin.infolist()}

        with zipfile.ZipFile(args.out, "w", allowZip64=True) as zout:
            for path in sorted(root.iterdir()):
                if not path.is_file():
                    continue
                src = signed_dir / path.name
                if not src.is_file():
                    src = path
                info = infos.get(path.name)
                if info is None:
                    zout.write(src, path.name)
                else:
                    zout.writestr(info, src.read_bytes())

        print(f"wrote {args.out}")
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
