"""Unit tests for the OreExcavation smali loader patch."""
import sys
import unittest
import zipfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mod" / "scripts"))

import patch_oreexc as pox  # noqa: E402

ACTIVITY_FIXTURE = """.class public Lcom/unity3d/player/UnityPlayerActivity;
.super Landroid/app/Activity;
.method protected onCreate(Landroid/os/Bundle;)V
    .locals 6
    const v2, 0x2
    new-array v1, v2, [Ljava/lang/Object;
    return-void
.end method
.method public static synthetic onCreate$cmZ64U5U(Landroid/app/Activity;Landroid/os/Bundle;)V
    return-void
.end method
"""


class TestPatchActivity(unittest.TestCase):
    def test_inserts_loadlibrary_and_bootstrap(self):
        out = pox.patch_activity(ACTIVITY_FIXTURE)
        self.assertIn('const-string v0, "oreexc"', out)
        self.assertIn("System;->loadLibrary", out)
        self.assertIn("OreexcBootstrap;->init", out)
        self.assertIn(".catch Ljava/lang/Throwable;", out)
        # original first instruction survives after the snippet
        self.assertLess(out.index("oreexc_after"), out.index("const v2, 0x2"))
        # catch line lives inside onCreate (before its .end method)
        oncreate = out[out.index(".method protected onCreate"):out.index(".end method")]
        self.assertIn(".catch", oncreate)

    def test_missing_oncreate_raises(self):
        with self.assertRaises(SystemExit):
            pox.patch_activity(".class public X;\n.end class\n")


class TestZipWithExtraEntries(unittest.TestCase):
    def test_adds_and_replaces(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src.apk"
            with zipfile.ZipFile(src, "w") as z:
                z.writestr("classes.dex", b"old")
                z.writestr("AndroidManifest.xml", b"m")
            out = Path(td) / "out.apk"
            pox.zip_with_extra_entries(src, out, {
                "classes2.dex": b"newdex",
                "lib/arm64-v8a/liboreexc.so": b"\x7fELFfake",
            })
            with zipfile.ZipFile(out) as z:
                self.assertEqual(z.namelist(),
                                 ["classes.dex", "AndroidManifest.xml",
                                  "classes2.dex", "lib/arm64-v8a/liboreexc.so"])
                self.assertEqual(z.read("classes2.dex"), b"newdex")
                self.assertEqual(z.read("classes.dex"), b"old")


if __name__ == "__main__":
    unittest.main()
