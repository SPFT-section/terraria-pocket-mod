"""Unit tests for the pure text patches in patch_terraria_base.py.

Fixtures are minimal smali/manifest snippets with the same method
signatures as the stock Terraria 1.4.6.2.1 base APK (verified against
an apktool decode; real runs assert replacement counts themselves).
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mod" / "scripts"))

import patch_terraria_base as ptb  # noqa: E402

LICENSE_FIXTURE = """.method public static checkLicense(Landroid/content/Context;)V
    .locals 2
    const-string v0, "LicenseClient"
    return-void
.end method
.method private other()V
    return-void
.end method
"""

SIG_FIXTURE = """.method public static verifyIntegrity(Landroid/content/Context;)V
    .locals 2
    throw_dummy
    return-void
.end method
.method public static verifySignatureMatches(Ljava/lang/String;)Z
    .locals 1
    const/4 v0, 0x0
    return v0
.end method
"""

MANIFEST_FIXTURE = """<manifest><application>
<meta-data android:name="com.android.vending.splits.required" android:value="true"/>
<meta-data android:name="com.android.vending.splits" android:value="x"></meta-data>
<meta-data android:name="com.android.vending.derived.apk.id" android:value="1"/>
<meta-data android:name="com.android.stamp.source" android:value="2"/>
<meta-data android:name="com.android.stamp.type" android:value="3"/>
<meta-data android:name="com.android.vending.BILLING" android:value="keep"/>
</application></manifest>
"""


class TestSmaliPatches(unittest.TestCase):
    def test_check_license_becomes_return_void(self):
        out = ptb.patch_license_client(LICENSE_FIXTURE)
        self.assertIn(".method public static checkLicense", out)
        self.assertNotIn('"LicenseClient"', out)
        # other methods untouched, exactly one return-void stub added
        self.assertIn("other()V", out)

    def test_signature_check_patches(self):
        out = ptb.patch_signature_check(SIG_FIXTURE)
        self.assertNotIn("throw_dummy", out)
        self.assertIn("const/4 v0, 0x1", out)

    def test_missing_method_raises(self):
        with self.assertRaises(SystemExit):
            ptb.patch_license_client(".method public static nope()V\n.end method\n")

    def test_double_method_raises(self):
        with self.assertRaises(SystemExit):
            ptb.patch_license_client(LICENSE_FIXTURE + LICENSE_FIXTURE)


class TestManifestStrip(unittest.TestCase):
    def test_strips_play_metas_keeps_billing(self):
        out, removed = ptb.strip_play_metas(MANIFEST_FIXTURE)
        self.assertEqual(removed["com.android.vending.splits.required"], 1)
        self.assertNotIn("splits.required", out)
        self.assertNotIn("stamp.source", out)
        self.assertIn("com.android.vending.BILLING", out)

    def test_missing_splits_required_raises(self):
        with self.assertRaises(SystemExit):
            ptb.strip_play_metas("<manifest/>\n")


STARTUP_FIXTURE = """.method public static declared-synchronized launch()V
    .locals 3
    invoke-static {v1, v2}, Lcom/pairip/VMRunner;->invoke(Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;
    return-void
.end method
"""

VMRUNNER_FIXTURE = """.method public static invoke(Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;
    .locals 4
    invoke-static {v0, v1}, Lcom/pairip/VMRunner;->executeVM([B[Ljava/lang/Object;)Ljava/lang/Object;
    return-object v0
.end method
"""


class TestVMPatches(unittest.TestCase):
    def test_launch_stubbed(self):
        out = ptb.patch_startup_launcher(STARTUP_FIXTURE)
        self.assertNotIn("VMRunner;->invoke", out)
        self.assertIn("return-void", out)

    def test_invoke_returns_null(self):
        out = ptb.patch_vmrunner(VMRUNNER_FIXTURE)
        self.assertNotIn("executeVM", out)
        self.assertIn("return-object v0", out)

    def test_strip_pairip_application(self):
        m = '<application android:name="com.pairip.application.Application" android:label="x">'
        out = ptb.strip_pairip_application(m)
        self.assertNotIn("com.pairip.application.Application", out)
        self.assertIn('android:label="x"', out)

    def test_strip_pairip_application_missing_raises(self):
        with self.assertRaises(SystemExit):
            ptb.strip_pairip_application("<application/>")


if __name__ == "__main__":
    unittest.main()
