package com.oreexc;

import android.content.Context;
import java.io.File;

/**
 * Compiled to classes2.dex in CI and added to the patched base APK.
 * Called from the smali patch in UnityPlayerActivity.onCreate right after
 * System.loadLibrary("oreexc"). Hands the native side a writable log path
 * in the app-specific external files dir (readable in the Files app at
 * Android/data/com.and.games505.Terraria/files/oreexc.log).
 */
public final class OreexcBootstrap {
    public static native void nativeInit(String logPath);

    public static void init(Context ctx) {
        try {
            File dir = ctx.getExternalFilesDir(null);
            if (dir == null) {
                dir = ctx.getFilesDir();
            }
            nativeInit(new File(dir, "oreexc.log").getAbsolutePath());
        } catch (Throwable ignored) {
            // fail soft: excavation logging is optional
        }
    }
}
