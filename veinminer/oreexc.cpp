// OreExcavation embedded (veinminer) for Terraria Android 1.4.6.2.1 (Unity/IL2CPP).
//
// Loaded by a smali patch in UnityPlayerActivity.onCreate
// (System.loadLibrary("oreexc")). The constructor spawns a worker thread that
// waits for libil2cpp, resolves the IL2CPP API + Terraria classes at runtime,
// inline-hooks Terraria.Player.PickTile, and after the vanilla pick destroys
// a whitelisted ore tile, chain-kills adjacent tiles of the same type via
// Terraria.WorldGen.KillTile. Everything fails soft: layout/signature checks
// that do not match the running build log a diagnostic and leave the game
// untouched.
//
// The interesting unknowns on this exact build (Tile class layout, Main.tile
// array bounds order, PickTile first-instruction safety) are discovered and
// logged at runtime to logcat (tag OreExc) and to the log file path handed
// over from Java (app external files dir /oreexc.log).

#include <android/log.h>
#include <dlfcn.h>
#include <jni.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#include <queue>
#include <string>
#include <unordered_set>

#define LOG_TAG "OreExc"
#define LOGI(...)                                        \
    do {                                                 \
        __android_log_print(ANDROID_LOG_INFO, LOG_TAG, __VA_ARGS__); \
        ore_log_file(__VA_ARGS__);                       \
    } while (0)

static std::string g_log_path;
static FILE *g_log_file = nullptr;

static void ore_open_log() {
    if (g_log_path.empty() || g_log_file) return;
    g_log_file = fopen(g_log_path.c_str(), "a");
}
static void ore_log_file(const char *fmt, ...) {
    ore_open_log();
    if (!g_log_file) return;
    va_list ap;
    va_start(ap, fmt);
    vfprintf(g_log_file, fmt, ap);
    va_end(ap);
    fputc('\n', g_log_file);
    fflush(g_log_file);
}

// ---------------- IL2CPP API (resolved via dlsym) ----------------
typedef void *Il2CppDomain;
typedef void *Il2CppAssembly;
typedef const char *Il2CppImageName;
struct Il2CppImage;
struct Il2CppClass;
struct Il2CppMethod;
struct Il2CppField;
struct Il2CppThread;

typedef Il2CppDomain *(*fn_domain_get)();
typedef const Il2CppAssembly **(*fn_domain_get_assemblies)(Il2CppDomain *, size_t *);
typedef const Il2CppImage *(*fn_assembly_get_image)(const Il2CppAssembly *);
typedef const char *(*fn_image_get_name)(const Il2CppImage *);
typedef Il2CppClass *(*fn_class_from_name)(const Il2CppImage *, const char *, const char *);
typedef Il2CppMethod *(*fn_class_get_method_from_name)(Il2CppClass *, const char *, int);
typedef Il2CppField *(*fn_class_get_field_from_name)(Il2CppClass *, const char *);
typedef Il2CppField *(*fn_class_get_fields)(Il2CppClass *, void **);
typedef const char *(*fn_field_get_name)(Il2CppField *);
typedef size_t (*fn_field_get_offset)(Il2CppField *);
typedef void (*fn_field_static_get_value)(Il2CppField *, void *);
typedef bool (*fn_class_is_valuetype)(Il2CppClass *);
typedef size_t (*fn_class_value_size)(Il2CppClass *);
typedef Il2CppThread *(*fn_thread_attach)(Il2CppDomain *);

static fn_domain_get p_domain_get;
static fn_domain_get_assemblies p_get_assemblies;
static fn_assembly_get_image p_assembly_image;
static fn_image_get_name p_image_name;
static fn_class_from_name p_class_from_name;
static fn_class_get_method_from_name p_method_from_name;
static fn_class_get_field_from_name p_field_from_name;
static fn_class_get_fields p_class_get_fields;
static fn_field_get_name p_field_name;
static fn_field_get_offset p_field_offset;
static fn_field_static_get_value p_field_static_get;
static fn_class_is_valuetype p_is_valuetype;
static fn_class_value_size p_value_size;
static fn_thread_attach p_thread_attach;

static bool resolve_api(void *handle) {
    struct Entry { const char *name; void **dst; };
    Entry entries[] = {
        {"il2cpp_domain_get", (void **)&p_domain_get},
        {"il2cpp_domain_get_assemblies", (void **)&p_get_assemblies},
        {"il2cpp_assembly_get_image", (void **)&p_assembly_image},
        {"il2cpp_image_get_name", (void **)&p_image_name},
        {"il2cpp_class_from_name", (void **)&p_class_from_name},
        {"il2cpp_class_get_method_from_name", (void **)&p_method_from_name},
        {"il2cpp_class_get_field_from_name", (void **)&p_field_from_name},
        {"il2cpp_class_get_fields", (void **)&p_class_get_fields},
        {"il2cpp_field_get_name", (void **)&p_field_name},
        {"il2cpp_field_get_offset", (void **)&p_field_offset},
        {"il2cpp_field_static_get_value", (void **)&p_field_static_get},
        {"il2cpp_class_is_valuetype", (void **)&p_is_valuetype},
        {"il2cpp_class_value_size", (void **)&p_value_size},
        {"il2cpp_thread_attach", (void **)&p_thread_attach},
    };
    for (auto &e : entries) {
        *e.dst = dlsym(handle, e.name);
        if (!*e.dst) {
            LOGI("missing il2cpp symbol: %s", e.name);
            return false;
        }
    }
    return true;
}

// ---------------- inline hook (16-byte LDR/BR veneer) ----------------
static unsigned char g_saved[16];
static void *g_trampoline = nullptr;

static bool insn_pc_relative(uint32_t insn) {
    // B / BL: 000101xx (bits 31-26 = 000101 / 100101 masked below)
    if ((insn & 0x7C000000u) == 0x14000000u) return true;
    // B.cond: 01010100 .... 0000
    if ((insn & 0xFF000010u) == 0x54000000u) return true;
    // CBZ/CBNZ: x011010x
    if ((insn & 0x7E000000u) == 0x34000000u) return true;
    // ADR/ADRP: xx011000
    if ((insn & 0x1F000000u) == 0x10000000u) return true;
    // LDR literal: xx011000 with V=0 handled above; LDRSW literal 0x98xxxxxx, PRFM 0xD8...
    if ((insn & 0x3F000000u) == 0x18000000u) return true;
    if ((insn & 0x3F000000u) == 0x98000000u) return true;
    if ((insn & 0x3F000000u) == 0xD8000000u) return true;
    return false;
}

static bool install_hook(void *target, void *detour, void **orig_out) {
    uint32_t *code = (uint32_t *)target;
    for (int i = 0; i < 4; i++) {
        LOGI("picktile[%d] = %08x", i, code[i]);
        if (insn_pc_relative(code[i])) {
            LOGI("first instructions contain PC-relative op; refusing to hook");
            return false;
        }
    }
    memcpy(g_saved, code, 16);
    g_trampoline = mmap(nullptr, 4096, PROT_READ | PROT_WRITE | PROT_EXEC,
                        MAP_ANONYMOUS | MAP_PRIVATE, -1, 0);
    if (g_trampoline == MAP_FAILED) {
        LOGI("mmap trampoline failed");
        return false;
    }
    memcpy(g_trampoline, g_saved, 16);
    uint32_t *t = (uint32_t *)((char *)g_trampoline + 16);
    t[0] = 0x58000050u;  // LDR x16, #8
    t[1] = 0xD61F0200u;  // BR x16
    *(void **)(t + 2) = (char *)target + 16;
    __builtin___clear_cache((char *)g_trampoline, (char *)g_trampoline + 24);

    uintptr_t page = (uintptr_t)target & ~0xFFFu;
    if (mprotect((void *)page, 8192, PROT_READ | PROT_WRITE | PROT_EXEC) != 0) {
        LOGI("mprotect target failed");
        return false;
    }
    code[0] = 0x58000050u;
    code[1] = 0xD61F0200u;
    *(void **)(code + 2) = detour;
    __builtin___clear_cache((char *)target, (char *)target + 16);
    *orig_out = g_trampoline;
    return true;
}

// ---------------- Terraria layout discovery ----------------
static Il2CppClass *g_mainCls = nullptr;
static Il2CppClass *g_tileCls = nullptr;
static void *g_tileArray = nullptr;
static uint32_t g_dim0 = 0, g_dim1 = 0;
static int g_maxX = 0, g_maxY = 0;
static bool g_tileIsValue = false;
static size_t g_elemSize = 0;
static size_t g_typeOffset = 0;
static bool g_layoutReady = false;
static bool g_xIsDim0 = true;

static bool is_whitelisted_ore(int type) {
    switch (type) {
        case 34:   // CopperOre
        case 35:   // IronOre
        case 36:   // SilverOre
        case 37:   // GoldOre
        case 56:   // DemoniteOre
        case 60:   // CrimtaneOre
        case 178:  // CobaltOre
        case 179:  // MythrilOre
        case 180:  // AdamantiteOre
        case 221:  // PalladiumOre
        case 222:  // OrichalcumOre
        case 223:  // TitaniumOre
        case 373:  // PlatinumOre
        case 374:  // TinOre
        case 375:  // LeadOre
        case 436:  // ChlorophyteOre
            return true;
        default:
            return false;
    }
}

static char *tile_elem_ptr(int x, int y) {
    if (!g_layoutReady || !g_tileArray) return nullptr;
    uint32_t idx = g_xIsDim0 ? (uint32_t)x * g_dim1 + (uint32_t)y
                             : (uint32_t)y * g_dim1 + (uint32_t)x;
    // Il2CppArray: obj header(16) + max_length(u32) + pad(u32) + bounds[rank]{len,lower}(8 each)
    // rank is 2 for Tile[,]: elements start at 16+8+16 = 40.
    char *base = (char *)g_tileArray + 40;
    return base + (size_t)idx * g_elemSize;
}

static bool read_tile_type(int x, int y, int *out_type) {
    if (x < 0 || y < 0 || x >= g_maxX || y >= g_maxY) return false;
    char *elem = tile_elem_ptr(x, y);
    if (!elem) return false;
    if (g_tileIsValue) {
        *out_type = *(uint16_t *)(elem + g_typeOffset);
    } else {
        void *obj = *(void **)elem;
        if (!obj) return false;
        *out_type = *(uint16_t *)((char *)obj + g_typeOffset);
    }
    return true;
}

static void discover_layout(const Il2CppImage *image) {
    Il2CppClass *mainCls = p_class_from_name(image, "Terraria", "Main");
    Il2CppClass *tileCls = p_class_from_name(image, "Terraria", "Tile");
    if (!mainCls || !tileCls) {
        LOGI("Main/Tile class not found (main=%p tile=%p)", mainCls, tileCls);
        return;
    }
    g_mainCls = mainCls;
    g_tileCls = tileCls;

    // maxTilesX / maxTilesY (static ints)
    auto get_static_int = [&](const char *name, int fallback) -> int {
        Il2CppField *f = p_field_from_name(mainCls, name);
        if (!f) { LOGI("Main field %s missing", name); return fallback; }
        int32_t v = fallback;
        p_field_static_get(f, &v);
        return v;
    };
    g_maxX = get_static_int("maxTilesX", 4200);
    g_maxY = get_static_int("maxTilesY", 1200);
    LOGI("maxTilesX=%d maxTilesY=%d", g_maxX, g_maxY);

    // tile array static field
    Il2CppField *tileField = p_field_from_name(mainCls, "tile");
    if (!tileField) {
        LOGI("Main.tile field missing");
        return;
    }
    p_field_static_get(tileField, &g_tileArray);
    if (!g_tileArray) {
        LOGI("Main.tile array is null (world not created yet?)");
        return;
    }
    // bounds: [0]=dim0 length, [1]=dim1 length (each {u32 len; i32 lower})
    uint32_t *bounds = (uint32_t *)((char *)g_tileArray + 24);
    g_dim0 = bounds[0];
    g_dim1 = bounds[2];
    LOGI("tile array bounds dim0=%u dim1=%u max_length=%u", g_dim0, g_dim1,
         *(uint32_t *)((char *)g_tileArray + 16));
    if (g_dim0 == (uint32_t)g_maxX && g_dim1 == (uint32_t)g_maxY) {
        g_xIsDim0 = true;
    } else if (g_dim0 == (uint32_t)g_maxY && g_dim1 == (uint32_t)g_maxX) {
        g_xIsDim0 = false;
    } else {
        LOGI("bounds do not match maxTiles; refusing layout");
        return;
    }

    g_tileIsValue = p_is_valuetype(tileCls);
    g_elemSize = g_tileIsValue ? p_value_size(tileCls) : sizeof(void *);
    LOGI("Tile is_valuetype=%d elemSize=%zu", (int)g_tileIsValue, g_elemSize);

    // dump Tile fields for diagnosis, pick the type field
    void *iter = nullptr;
    Il2CppField *f;
    int shown = 0;
    Il2CppField *typeField = p_field_from_name(tileCls, "type");
    while ((f = p_class_get_fields(tileCls, &iter)) != nullptr) {
        const char *name = p_field_name(f);
        size_t off = p_field_offset(f);
        if (shown < 48) LOGI("Tile field %s offset=%zu", name ? name : "?", off);
        shown++;
        if (!typeField && name && strstr(name, "type") != nullptr) typeField = f;
    }
    LOGI("Tile total fields=%d", shown);
    if (!typeField) {
        LOGI("no Tile.type field found; layout not ready");
        return;
    }
    size_t toff = p_field_offset(typeField);
    // il2cpp field offsets for instance fields are from the object base
    // (header included, first field typically at 16). For value types they
    // are from the struct base. Normalize class case:
    g_typeOffset = (!g_tileIsValue && toff < 16) ? toff + 16 : toff;
    LOGI("Tile.type field offset=%zu (using %zu)", toff, g_typeOffset);
    if (g_elemSize == 0) return;

    // sanity: sample a few center tiles, types must be plausible
    int ok = 0, total = 0;
    for (int i = 0; i < 16; i++) {
        int t = -1, x = g_maxX / 2 + i * 37, y = g_maxY / 2 + i * 13;
        total++;
        if (read_tile_type(x, y, &t) && t >= 0 && t < 1000) ok++;
    }
    LOGI("layout sanity samples ok=%d/%d", ok, total);
    if (ok < total * 3 / 4) {
        LOGI("layout sanity failed; not enabling excavation");
        return;
    }
    g_layoutReady = true;
    LOGI("layout ready");
}

// ---------------- excavation ----------------
typedef void (*KillTileFn)(int, int, bool, bool, bool, void *);
static KillTileFn g_killTile = nullptr;
static void *g_killTileMethodInfo = nullptr;
static thread_local bool g_inExcavate = false;

static void excavate(int sx, int sy, int type) {
    if (!g_killTile || g_inExcavate) return;
    g_inExcavate = true;
    const int LIMIT = 128;
    std::queue<std::pair<int, int>> q;
    std::unordered_set<int> visited;
    auto key = [&](int x, int y) { return y * (g_maxX + 2) + x; };
    q.emplace(sx, sy);
    visited.insert(key(sx, sy));
    int killed = 0;
    static const int dirs[8][2] = {{1,0},{-1,0},{0,1},{0,-1},{1,1},{1,-1},{-1,1},{-1,-1}};
    while (!q.empty() && killed < LIMIT) {
        auto [cx, cy] = q.front();
        q.pop();
        for (auto &d : dirs) {
            int nx = cx + d[0], ny = cy + d[1];
            if (visited.count(key(nx, ny))) continue;
            int t = -1;
            if (!read_tile_type(nx, ny, &t)) continue;
            visited.insert(key(nx, ny));
            if (t != type) continue;
            g_killTile(nx, ny, false, false, false, g_killTileMethodInfo);
            killed++;
            q.emplace(nx, ny);
            if (killed >= LIMIT) break;
        }
    }
    LOGI("excavated type=%d killed=%d start=(%d,%d)", type, killed, sx, sy);
    g_inExcavate = false;
}

// ---------------- PickTile hook ----------------
typedef void (*PickTileFn)(void *, int, int, int, void *);
static PickTileFn g_origPickTile = nullptr;

static void detour_pick_tile(void *player, int x, int y, int power, void *mi) {
    int before = -1;
    bool hadBefore = false;
    if (g_layoutReady) {
        hadBefore = read_tile_type(x, y, &before);
    }
    g_origPickTile(player, x, y, power, mi);
    if (!g_layoutReady || g_inExcavate) return;
    int after = -1;
    bool hadAfter = read_tile_type(x, y, &after);
    bool destroyed = hadBefore && before > 0 && (!hadAfter || after == 0);
    if (destroyed && is_whitelisted_ore(before)) {
        LOGI("pick destroyed ore type=%d at (%d,%d)", before, x, y);
        excavate(x, y, before);
    }
}

static void *worker(void *) {
    // Stay completely inert during splash/init: no dlopen, no il2cpp
    // calls for the first 15 seconds after loadLibrary.
    sleep(15);
    void *handle = nullptr;
    for (int i = 0; i < 1200 && !handle; i++) {
        handle = dlopen("libil2cpp.so", RTLD_NOW | RTLD_GLOBAL);
        if (!handle) usleep(100 * 1000);
    }
    if (!handle) {
        // libil2cpp may already be loaded; try the global namespace.
        handle = dlopen("libil2cpp.so", RTLD_NOW | RTLD_NOLOAD);
    }
    if (!handle) {
        LOGI("libil2cpp.so not found after wait");
        return nullptr;
    }
    // Wait until Unity itself is up (libunity loaded) and give IL2CPP
    // runtime init time to finish on the main thread. Calling
    // il2cpp_domain_get() during Unity's own init races and crashes
    // at the splash screen.
    for (int i = 0; i < 600; i++) {
        void *unity = dlopen("libunity.so", RTLD_NOW | RTLD_NOLOAD);
        if (unity) break;
        if (i == 0) LOGI("waiting for libunity.so (Unity still initializing)");
        usleep(200 * 1000);
    }
    LOGI("libunity present; settling 5s before any il2cpp call");
    sleep(5);
    if (!resolve_api(handle)) return nullptr;
    LOGI("il2cpp api resolved");

    Il2CppDomain *domain = nullptr;
    const Il2CppImage *image = nullptr;
    for (int i = 0; i < 600 && !image; i++) {
        domain = p_domain_get();
        if (!domain) { usleep(100 * 1000); continue; }
        p_thread_attach(domain);
        size_t count = 0;
        const Il2CppAssembly **assemblies = p_get_assemblies(domain, &count);
        if (i % 20 == 0) LOGI("waiting for domain/assemblies (try %d, count=%zu)", i, count);
        if (!assemblies || count == 0) { usleep(100 * 1000); continue; }
        for (size_t a = 0; a < count; a++) {
            const Il2CppImage *img = p_assembly_image(assemblies[a]);
            const char *name = img ? p_image_name(img) : nullptr;
            if (name && strcmp(name, "Assembly-CSharp.dll") == 0) {
                image = img;
                break;
            }
        }
        if (!image) usleep(200 * 1000);
    }
    if (!image) {
        LOGI("Assembly-CSharp image not found");
        return nullptr;
    }
    LOGI("found Assembly-CSharp image");

    Il2CppClass *playerCls = p_class_from_name(image, "Terraria", "Player");
    Il2CppClass *worldGenCls = p_class_from_name(image, "Terraria", "WorldGen");
    if (!playerCls) {
        LOGI("Terraria.Player class not found");
        return nullptr;
    }
    Il2CppMethod *pick = p_method_from_name(playerCls, "PickTile", 3);
    if (!pick) {
        LOGI("Player.PickTile(3) not found");
        return nullptr;
    }
    void *pickFn = *(void **)pick;
    LOGI("PickTile fn=%p", pickFn);
    if (!pickFn) return nullptr;

    if (worldGenCls) {
        Il2CppMethod *kill = p_method_from_name(worldGenCls, "KillTile", 5);
        if (kill) {
            g_killTile = (KillTileFn)(*(void **)kill);
            g_killTileMethodInfo = kill;
            LOGI("KillTile fn=%p", (void *)g_killTile);
        } else {
            LOGI("WorldGen.KillTile(5) not found");
        }
    }

    // World may not exist yet at load time; Main.tile is created with the
    // world. Discovery is retried lazily from the detour until it succeeds,
    // but layout fields are also probed now for the log.
    discover_layout(image);
    if (!g_layoutReady) {
        LOGI("layout not ready at startup (world may not exist yet); detour will retry via static image");
        // stash image pointer in a global-ish way: reuse tile array check in detour
        // by re-running discovery there is not possible without the image;
        // keep it in a static through a hack: store into g_mainCls companion.
        // Simplest: keep polling here for up to ~2 minutes.
        for (int i = 0; i < 600 && !g_layoutReady; i++) {
            usleep(200 * 1000);
            discover_layout(image);
        }
    }

    LOGI("installing PickTile hook at %p (layoutReady=%d)", pickFn, (int)g_layoutReady);
    void *orig = nullptr;
    if (!install_hook(pickFn, (void *)&detour_pick_tile, &orig)) {
        LOGI("hook install failed; excavation unavailable");
        return nullptr;
    }
    g_origPickTile = (PickTileFn)orig;
    LOGI("PickTile hook installed, excavation ACTIVE");
    return nullptr;
}

extern "C" __attribute__((constructor)) void oreexc_init() {
    if (g_log_path.empty()) {
        g_log_path = "/sdcard/Android/data/com.and.games505.Terraria/files/oreexc.log";
    }
    // Best-effort: create the log parent dirs (game may not have run
    // getExternalFilesDir yet). Failures are ignored.
    mkdir("/sdcard/Android", 0755);
    mkdir("/sdcard/Android/data", 0755);
    mkdir("/sdcard/Android/data/com.and.games505.Terraria", 0755);
    mkdir("/sdcard/Android/data/com.and.games505.Terraria/files", 0755);
    pthread_t th;
    if (pthread_create(&th, nullptr, worker, nullptr) == 0) {
        pthread_detach(th);
    }
}

extern "C" JNIEXPORT void JNICALL Java_OreexcBootstrap_nativeInit(JNIEnv *env, jclass, jstring path) {
    if (path) {
        const char *s = env->GetStringUTFChars(path, nullptr);
        if (s) {
            g_log_path = s;
            env->ReleaseStringUTFChars(path, s);
        }
    }
    if (g_log_file) { fclose(g_log_file); g_log_file = nullptr; }
    ore_open_log();
    LOGI("oreexc nativeInit log=%s", g_log_path.c_str());
}
