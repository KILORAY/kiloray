/*
 * KILORAY Native iOS UIKit View-Hierarchy Dumper (Zero-OCR, <5ms)
 * Compiled as ARM64 PLATFORM_IOS dylib using pure C + dynamic ObjC runtime lookup.
 *
 * Trigger protocol (zero port conflicts across SpringBoard + foreground Apps):
 *   Host writes a unique request token to /tmp/kiloray-uitree.req inside the guest.
 *   The active UIKit app (UIApplicationStateActive == 0, or SpringBoard fallback)
 *   walks UIApplication.sharedApplication.windows on the main queue and atomically
 *   writes /tmp/kiloray-uitree.json with Android-compatible UI node attributes.
 */
#include <dlfcn.h>
#include <math.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

typedef void *id;
typedef void *Class;
typedef void *SEL;
typedef double CGFloat;

typedef struct { CGFloat x, y; } CGPoint;
typedef struct { CGFloat width, height; } CGSize;
typedef struct { CGPoint origin; CGSize size; } CGRect;

/* Dynamic ObjC & GCD function pointers (no iOS SDK headers required) */
static Class (*fn_objc_getClass)(const char *);
static SEL (*fn_sel_registerName)(const char *);
static const char *(*fn_object_getClassName)(id);
static void *fn_objc_msgSend;
static void (*fn_dispatch_async_f)(void *, void *, void (*)(void *));
static void *sym_main_queue;

#define MSG0(r, obj, sel)        ((r (*)(id, SEL))fn_objc_msgSend)((obj), (sel))
#define MSG1(r, obj, sel, a1)    ((r (*)(id, SEL, __typeof__(a1)))fn_objc_msgSend)((obj), (sel), (a1))
#define MSG2(r, obj, sel, a1, a2) ((r (*)(id, SEL, __typeof__(a1), __typeof__(a2)))fn_objc_msgSend)((obj), (sel), (a1), (a2))

typedef struct {
    char *buf;
    size_t len;
    size_t cap;
} StrBuf;

static void sb_init(StrBuf *sb, size_t cap) {
    sb->buf = (char *)malloc(cap);
    sb->len = 0;
    sb->cap = sb->buf ? cap : 0;
    if (sb->buf) sb->buf[0] = '\0';
}

static void sb_append(StrBuf *sb, const char *s, size_t n) {
    if (!sb->buf || n == 0) return;
    if (sb->len + n + 1 > sb->cap) {
        size_t ncap = sb->cap * 2 + n + 1024;
        char *nb = (char *)realloc(sb->buf, ncap);
        if (!nb) return;
        sb->buf = nb;
        sb->cap = ncap;
    }
    memcpy(sb->buf + sb->len, s, n);
    sb->len += n;
    sb->buf[sb->len] = '\0';
}

static void sb_puts(StrBuf *sb, const char *s) {
    if (s) sb_append(sb, s, strlen(s));
}

static void sb_json_str(StrBuf *sb, const char *s) {
    sb_append(sb, "\"", 1);
    if (s) {
        for (const unsigned char *p = (const unsigned char *)s; *p; p++) {
            unsigned char c = *p;
            if (c == '"') sb_puts(sb, "\\\"");
            else if (c == '\\') sb_puts(sb, "\\\\");
            else if (c == '\n') sb_puts(sb, "\\n");
            else if (c == '\r') sb_puts(sb, "\\r");
            else if (c == '\t') sb_puts(sb, "\\t");
            else if (c < 0x20) {
                char esc[8];
                snprintf(esc, sizeof(esc), "\\u%04x", c);
                sb_puts(sb, esc);
            } else {
                sb_append(sb, (const char *)p, 1);
            }
        }
    }
    sb_append(sb, "\"", 1);
}

static SEL s_respondsToSelector;
static SEL s_UTF8String;
static SEL s_sharedApplication;
static SEL s_applicationState;
static SEL s_windows;
static SEL s_count;
static SEL s_objectAtIndex;
static SEL s_subviews;
static SEL s_isHidden;
static SEL s_alpha;
static SEL s_bounds;
static SEL s_convertRectToView;
static SEL s_isUserInteractionEnabled;
static SEL s_accessibilityIdentifier;
static SEL s_accessibilityLabel;
static SEL s_text;
static SEL s_currentTitle;
static SEL s_placeholder;
static SEL s_mainBundle;
static SEL s_bundleIdentifier;
static SEL s_mainScreen;
static SEL s_scale;
static SEL s_icon;
static SEL s_displayName;
static SEL s_title;
static SEL s_accessibilityValue;

static bool responds(id obj, SEL sel) {
    if (!obj || !sel) return false;
    return MSG1(bool, obj, s_respondsToSelector, sel);
}

static const char *nsstr_utf8(id ns) {
    if (!ns || !responds(ns, s_UTF8String)) return NULL;
    return MSG0(const char *, ns, s_UTF8String);
}

static void dump_view(StrBuf *sb, id view, CGFloat screen_w, CGFloat screen_h, CGFloat scale, int depth, int *node_count) {
    if (!view || depth > 40 || *node_count > 600) return;
    if (responds(view, s_isHidden) && MSG0(bool, view, s_isHidden)) return;
    if (responds(view, s_alpha)) {
        CGFloat a = MSG0(CGFloat, view, s_alpha);
        if (a < 0.02) return;
    }

    CGRect b = { {0, 0}, {0, 0} };
    CGRect f = { {0, 0}, {0, 0} };
    if (responds(view, s_bounds) && responds(view, s_convertRectToView)) {
        b = MSG0(CGRect, view, s_bounds);
        f = MSG2(CGRect, view, s_convertRectToView, b, (id)NULL);
    }

    const char *cls = fn_object_getClassName ? fn_object_getClassName(view) : "UIView";
    const char *aid = responds(view, s_accessibilityIdentifier) ? nsstr_utf8(MSG0(id, view, s_accessibilityIdentifier)) : NULL;
    const char *alabel = responds(view, s_accessibilityLabel) ? nsstr_utf8(MSG0(id, view, s_accessibilityLabel)) : NULL;
    const char *txt = NULL;
    if (responds(view, s_text)) txt = nsstr_utf8(MSG0(id, view, s_text));
    if ((!txt || !txt[0]) && responds(view, s_currentTitle)) txt = nsstr_utf8(MSG0(id, view, s_currentTitle));
    if ((!txt || !txt[0]) && responds(view, s_title)) txt = nsstr_utf8(MSG0(id, view, s_title));
    if ((!txt || !txt[0]) && responds(view, s_placeholder)) txt = nsstr_utf8(MSG0(id, view, s_placeholder));
    if ((!txt || !txt[0]) && responds(view, s_icon)) {
        id ico = MSG0(id, view, s_icon);
        if (ico && responds(ico, s_displayName)) txt = nsstr_utf8(MSG0(id, ico, s_displayName));
    }
    if ((!alabel || !alabel[0]) && responds(view, s_accessibilityValue)) {
        alabel = nsstr_utf8(MSG0(id, view, s_accessibilityValue));
    }
    bool clickable = responds(view, s_isUserInteractionEnabled) && MSG0(bool, view, s_isUserInteractionEnabled);

    /* Skip duplicate decorative SpringBoard label-view wrappers that have no text */
    bool is_deco_label = aid && strcmp(aid, "label-view") == 0 && (!txt || !txt[0]);
    bool interesting = !is_deco_label && (
                       (txt && txt[0]) || (alabel && alabel[0]) || (aid && aid[0]) ||
                       (clickable && f.size.width >= 12.0 && f.size.height >= 12.0 &&
                        (strstr(cls, "Button") || strstr(cls, "Field") || strstr(cls, "Switch") ||
                         strstr(cls, "Cell") || strstr(cls, "Control") || strstr(cls, "TabBar"))));

    if (interesting && f.size.width >= 2.0 && f.size.height >= 2.0 &&
        f.origin.x + f.size.width > 0 && f.origin.y + f.size.height > 0 &&
        f.origin.x < screen_w && f.origin.y < screen_h) {
        if (*node_count > 0) sb_append(sb, ",", 1);
        (*node_count)++;
        int x1 = (int)llround(f.origin.x * scale);
        int y1 = (int)llround(f.origin.y * scale);
        int x2 = (int)llround((f.origin.x + f.size.width) * scale);
        int y2 = (int)llround((f.origin.y + f.size.height) * scale);
        char num[256];
        sb_puts(sb, "{\"class\":");
        sb_json_str(sb, cls);
        sb_puts(sb, ",\"id\":");
        sb_json_str(sb, aid ? aid : "");
        sb_puts(sb, ",\"text\":");
        sb_json_str(sb, txt ? txt : "");
        sb_puts(sb, ",\"desc\":");
        sb_json_str(sb, alabel ? alabel : "");
        snprintf(num, sizeof(num),
                 ",\"clickable\":%s,\"bounds\":[%d,%d,%d,%d],\"norm\":[%.4f,%.4f,%.4f,%.4f]}",
                 clickable ? "true" : "false", x1, y1, x2, y2,
                 screen_w > 0 ? f.origin.x / screen_w : 0.0,
                 screen_h > 0 ? f.origin.y / screen_h : 0.0,
                 screen_w > 0 ? (f.origin.x + f.size.width) / screen_w : 0.0,
                 screen_h > 0 ? (f.origin.y + f.size.height) / screen_h : 0.0);
        sb_puts(sb, num);
    }

    if (responds(view, s_subviews)) {
        id subs = MSG0(id, view, s_subviews);
        if (subs && responds(subs, s_count)) {
            unsigned long cnt = MSG0(unsigned long, subs, s_count);
            for (unsigned long i = 0; i < cnt; i++) {
                id child = MSG1(id, subs, s_objectAtIndex, i);
                dump_view(sb, child, screen_w, screen_h, scale, depth + 1, node_count);
            }
        }
    }
}

static char g_last_token[64];

static void perform_dump_on_main(void *ctx) {
    char *req_token = (char *)ctx;
    Class app_cls = fn_objc_getClass("UIApplication");
    if (!app_cls) { free(req_token); return; }
    id app = MSG0(id, (id)app_cls, s_sharedApplication);
    if (!app) { free(req_token); return; }

    Class bundle_cls = fn_objc_getClass("NSBundle");
    id main_bundle = bundle_cls ? MSG0(id, (id)bundle_cls, s_mainBundle) : NULL;
    const char *bid = (main_bundle && responds(main_bundle, s_bundleIdentifier))
        ? nsstr_utf8(MSG0(id, main_bundle, s_bundleIdentifier)) : "";
    bool is_sb = bid && strcmp(bid, "com.apple.springboard") == 0;

    long state = responds(app, s_applicationState) ? MSG0(long, app, s_applicationState) : -1;
    if (state != 0 && !is_sb) {
        free(req_token);
        return;
    }

    CGFloat screen_w = 390.0, screen_h = 844.0, scale = 2.0;
    Class scr_cls = fn_objc_getClass("UIScreen");
    if (scr_cls) {
        id scr = MSG0(id, (id)scr_cls, s_mainScreen);
        if (scr) {
            if (responds(scr, s_bounds)) {
                CGRect sb_rect = MSG0(CGRect, scr, s_bounds);
                if (sb_rect.size.width > 10 && sb_rect.size.height > 10) {
                    screen_w = sb_rect.size.width;
                    screen_h = sb_rect.size.height;
                }
            }
            if (responds(scr, s_scale)) {
                CGFloat sc = MSG0(CGFloat, scr, s_scale);
                if (sc >= 1.0 && sc <= 4.0) scale = sc;
            }
        }
    }

    StrBuf sb;
    sb_init(&sb, 32768);
    char hdr[256];
    sb_puts(&sb, "{\"token\":");
    sb_json_str(&sb, req_token);
    sb_puts(&sb, ",\"bundle_id\":");
    sb_json_str(&sb, bid ? bid : "");
    snprintf(hdr, sizeof(hdr), ",\"pid\":%d,\"width\":%d,\"height\":%d,\"scale\":%.1f,\"nodes\":[",
             (int)getpid(), (int)llround(screen_w * scale), (int)llround(screen_h * scale), scale);
    sb_puts(&sb, hdr);

    int node_count = 0;
    id wins = responds(app, s_windows) ? MSG0(id, app, s_windows) : NULL;
    if (wins && responds(wins, s_count)) {
        unsigned long wcnt = MSG0(unsigned long, wins, s_count);
        for (unsigned long i = 0; i < wcnt; i++) {
            id w = MSG1(id, wins, s_objectAtIndex, i);
            dump_view(&sb, w, screen_w, screen_h, scale, 0, &node_count);
        }
    }
    sb_puts(&sb, "]}\n");

    const char *tmp_path = is_sb ? "/tmp/kiloray-uitree-sb.tmp" : "/tmp/kiloray-uitree.tmp";
    const char *out_path = is_sb ? "/tmp/kiloray-uitree-sb.json" : "/tmp/kiloray-uitree.json";
    FILE *fp = fopen(tmp_path, "wb");
    if (fp) {
        fwrite(sb.buf, 1, sb.len, fp);
        fclose(fp);
        chmod(tmp_path, 0644);
        rename(tmp_path, out_path);
    }
    free(sb.buf);
    free(req_token);
}

static void *watcher_thread(void *arg) {
    (void)arg;
    /* Wait briefly for UIKit to finish bootstrap */
    usleep(800000);
    if (!fn_objc_getClass("UIApplication")) {
        return NULL;
    }
    for (;;) {
        FILE *fp = fopen("/tmp/kiloray-uitree.req", "rb");
        if (fp) {
            char tok[64] = {0};
            size_t n = fread(tok, 1, sizeof(tok) - 1, fp);
            fclose(fp);
            while (n > 0 && (tok[n - 1] == '\n' || tok[n - 1] == '\r' || tok[n - 1] == ' ')) {
                tok[--n] = '\0';
            }
            if (n > 0 && strcmp(tok, g_last_token) != 0) {
                strncpy(g_last_token, tok, sizeof(g_last_token) - 1);
                char *copy = strdup(tok);
                if (copy && fn_dispatch_async_f && sym_main_queue) {
                    fn_dispatch_async_f(sym_main_queue, copy, perform_dump_on_main);
                } else {
                    free(copy);
                }
            }
        }
        usleep(40000);
    }
    return NULL;
}

/* =========================================================================
 * KILORAY iOS True-Device Stealth Engine (Runtime ObjC Swizzling)
 * Reads /tmp/kiloray-device-profile.json pushed by host device_authenticity.py
 * Spoofs UIDevice (name/battery/IDFV), CTCarrier (MCC/MNC/carrier),
 * hides jailbreak & idroid container paths/URL schemes for third-party Apps.
 * ========================================================================= */
typedef void *Method;
typedef void *IMP;
static Method (*fn_class_getInstanceMethod)(Class, SEL);
static IMP (*fn_method_setImplementation)(Method, IMP);
static IMP (*fn_method_getImplementation)(Method);

typedef struct {
    bool loaded;
    char device_name[128];
    char carrier_name[64];
    char mcc[16];
    char mnc[16];
    char iso_country[16];
    char idfv[64];
    float battery_level;
} StealthProfile;

static StealthProfile g_stealth = {0};
static bool (*orig_fileExistsAtPath)(id, SEL, id);
static bool (*orig_fileExistsAtPathIsDir)(id, SEL, id, bool *);
static bool (*orig_canOpenURL)(id, SEL, id);
static SEL s_stringWithUTF8String;
static SEL s_initWithUUIDString;
static SEL s_alloc;
static SEL s_absoluteString;

static bool json_extract_str(const char *json, const char *key, char *out, size_t out_sz) {
    char pat[96];
    snprintf(pat, sizeof(pat), "\"%s\"", key);
    const char *p = strstr(json, pat);
    if (!p) return false;
    p += strlen(pat);
    while (*p == ' ' || *p == '\t' || *p == ':') p++;
    if (*p != '"') return false;
    p++;
    size_t i = 0;
    while (*p && *p != '"' && i + 1 < out_sz) {
        if (*p == '\\' && p[1]) p++;
        out[i++] = *p++;
    }
    out[i] = '\0';
    return i > 0;
}

static bool json_extract_int(const char *json, const char *key, int *out) {
    char pat[96];
    snprintf(pat, sizeof(pat), "\"%s\"", key);
    const char *p = strstr(json, pat);
    if (!p) return false;
    p += strlen(pat);
    while (*p == ' ' || *p == '\t' || *p == ':') p++;
    if ((*p >= '0' && *p <= '9') || *p == '-') {
        *out = atoi(p);
        return true;
    }
    return false;
}

static void stealth_load_profile(void) {
    FILE *fp = fopen("/tmp/kiloray-device-profile.json", "rb");
    if (!fp) return;
    char buf[8192];
    size_t n = fread(buf, 1, sizeof(buf) - 1, fp);
    fclose(fp);
    if (n == 0) return;
    buf[n] = '\0';
    json_extract_str(buf, "device_name", g_stealth.device_name, sizeof(g_stealth.device_name));
    json_extract_str(buf, "carrier_name", g_stealth.carrier_name, sizeof(g_stealth.carrier_name));
    if (!g_stealth.carrier_name[0]) {
        json_extract_str(buf, "name", g_stealth.carrier_name, sizeof(g_stealth.carrier_name));
    }
    json_extract_str(buf, "mcc", g_stealth.mcc, sizeof(g_stealth.mcc));
    json_extract_str(buf, "mnc", g_stealth.mnc, sizeof(g_stealth.mnc));
    json_extract_str(buf, "iso", g_stealth.iso_country, sizeof(g_stealth.iso_country));
    json_extract_str(buf, "idfv", g_stealth.idfv, sizeof(g_stealth.idfv));
    int lvl = 72;
    if (json_extract_int(buf, "level", &lvl) && lvl >= 5 && lvl <= 99) {
        g_stealth.battery_level = (float)lvl / 100.0f;
    } else {
        g_stealth.battery_level = 0.72f;
    }
    g_stealth.loaded = true;
}

static id make_nsstring(const char *s) {
    if (!s || !s[0]) return NULL;
    Class cls = fn_objc_getClass("NSString");
    if (!cls) return NULL;
    return MSG1(id, (id)cls, s_stringWithUTF8String, s);
}

static const char *nsstring_to_cstr(id s) {
    if (!s || !responds(s, s_UTF8String)) return NULL;
    return MSG0(const char *, s, s_UTF8String);
}

static bool is_hidden_jb_path(const char *p) {
    if (!p) return false;
    static const char *const kHidden[] = {
        "/var/jb", "ellekit", "idroid", "kiloray-uitree", "kiloray-device-profile",
        "MobileSubstrate", "Cydia", "Sileo", "Zebra", "Frida", "frida-server",
        "/usr/sbin/sshd", "/bin/bash", "/etc/apt", "/private/var/lib/apt",
        "/private/var/lib/cydia", "/Applications/Cydia.app", "/Applications/Sileo.app",
        NULL
    };
    for (int i = 0; kHidden[i]; i++) {
        if (strstr(p, kHidden[i]) != NULL) return true;
    }
    return false;
}

static bool is_hidden_jb_url(const char *u) {
    if (!u) return false;
    static const char *const kSchemes[] = {
        "cydia://", "sileo://", "zbra://", "filza://", "undecimus://", "trollstore://", NULL
    };
    for (int i = 0; kSchemes[i]; i++) {
        if (strncasecmp(u, kSchemes[i], strlen(kSchemes[i])) == 0) return true;
    }
    return false;
}

static id hook_device_name(id self, SEL _cmd) {
    (void)self; (void)_cmd;
    id s = make_nsstring(g_stealth.device_name);
    return s ? s : make_nsstring("iPhone");
}
static float hook_battery_level(id self, SEL _cmd) {
    (void)self; (void)_cmd;
    return g_stealth.battery_level > 0.0f ? g_stealth.battery_level : 0.72f;
}
static long hook_battery_state(id self, SEL _cmd) {
    (void)self; (void)_cmd;
    return 1; /* UIDeviceBatteryStateUnplugged */
}
static bool hook_battery_monitoring(id self, SEL _cmd) {
    (void)self; (void)_cmd;
    return true;
}
static id hook_idfv(id self, SEL _cmd) {
    (void)self; (void)_cmd;
    Class cls = fn_objc_getClass("NSUUID");
    id uuid_str = make_nsstring(g_stealth.idfv);
    if (!cls || !uuid_str) return NULL;
    id obj = MSG0(id, (id)cls, s_alloc);
    return obj ? MSG1(id, obj, s_initWithUUIDString, uuid_str) : NULL;
}
static id hook_carrier_name(id self, SEL _cmd) {
    (void)self; (void)_cmd;
    return make_nsstring(g_stealth.carrier_name);
}
static id hook_carrier_mcc(id self, SEL _cmd) {
    (void)self; (void)_cmd;
    return make_nsstring(g_stealth.mcc);
}
static id hook_carrier_mnc(id self, SEL _cmd) {
    (void)self; (void)_cmd;
    return make_nsstring(g_stealth.mnc);
}
static id hook_carrier_iso(id self, SEL _cmd) {
    (void)self; (void)_cmd;
    return make_nsstring(g_stealth.iso_country);
}
static bool hook_fileExistsAtPath(id self, SEL _cmd, id path) {
    const char *p = nsstring_to_cstr(path);
    if (is_hidden_jb_path(p)) return false;
    return orig_fileExistsAtPath ? orig_fileExistsAtPath(self, _cmd, path) : false;
}
static bool hook_fileExistsAtPathIsDir(id self, SEL _cmd, id path, bool *isDir) {
    const char *p = nsstring_to_cstr(path);
    if (is_hidden_jb_path(p)) return false;
    return orig_fileExistsAtPathIsDir ? orig_fileExistsAtPathIsDir(self, _cmd, path, isDir) : false;
}
static bool hook_canOpenURL(id self, SEL _cmd, id url) {
    if (url && responds(url, s_absoluteString)) {
        const char *u = nsstring_to_cstr(MSG0(id, url, s_absoluteString));
        if (is_hidden_jb_url(u)) return false;
    }
    return orig_canOpenURL ? orig_canOpenURL(self, _cmd, url) : false;
}

static void swizzle_method(const char *cls_name, const char *sel_name, IMP replacement, IMP *orig_out) {
    Class cls = fn_objc_getClass(cls_name);
    if (!cls) return;
    SEL sel = fn_sel_registerName(sel_name);
    Method m = fn_class_getInstanceMethod(cls, sel);
    if (!m) return;
    IMP old = fn_method_getImplementation(m);
    if (orig_out) *orig_out = old;
    fn_method_setImplementation(m, replacement);
}

static void kiloray_stealth_init(void) {
    fn_class_getInstanceMethod = (Method (*)(Class, SEL))dlsym(RTLD_DEFAULT, "class_getInstanceMethod");
    fn_method_setImplementation = (IMP (*)(Method, IMP))dlsym(RTLD_DEFAULT, "method_setImplementation");
    fn_method_getImplementation = (IMP (*)(Method))dlsym(RTLD_DEFAULT, "method_getImplementation");
    if (!fn_class_getInstanceMethod || !fn_method_setImplementation || !fn_method_getImplementation) {
        return;
    }
    s_stringWithUTF8String = fn_sel_registerName("stringWithUTF8String:");
    s_initWithUUIDString = fn_sel_registerName("initWithUUIDString:");
    s_alloc = fn_sel_registerName("alloc");
    s_absoluteString = fn_sel_registerName("absoluteString");

    /* Never interfere with SpringBoard/system daemons' own file lookups */
    bool is_system_proc = false;
    Class bundle_cls = fn_objc_getClass("NSBundle");
    if (bundle_cls) {
        id mb = MSG0(id, (id)bundle_cls, s_mainBundle);
        const char *bid = mb ? nsstring_to_cstr(MSG0(id, mb, s_bundleIdentifier)) : NULL;
        if (!bid || strncmp(bid, "com.apple.", 10) == 0) {
            is_system_proc = true;
        }
    }

    stealth_load_profile();
    if (g_stealth.loaded) {
        if (g_stealth.device_name[0]) {
            swizzle_method("UIDevice", "name", (IMP)hook_device_name, NULL);
        }
        swizzle_method("UIDevice", "batteryLevel", (IMP)hook_battery_level, NULL);
        swizzle_method("UIDevice", "batteryState", (IMP)hook_battery_state, NULL);
        swizzle_method("UIDevice", "isBatteryMonitoringEnabled", (IMP)hook_battery_monitoring, NULL);
        if (g_stealth.idfv[0]) {
            swizzle_method("UIDevice", "identifierForVendor", (IMP)hook_idfv, NULL);
        }
        if (g_stealth.carrier_name[0]) {
            swizzle_method("CTCarrier", "carrierName", (IMP)hook_carrier_name, NULL);
        }
        if (g_stealth.mcc[0]) {
            swizzle_method("CTCarrier", "mobileCountryCode", (IMP)hook_carrier_mcc, NULL);
        }
        if (g_stealth.mnc[0]) {
            swizzle_method("CTCarrier", "mobileNetworkCode", (IMP)hook_carrier_mnc, NULL);
        }
        if (g_stealth.iso_country[0]) {
            swizzle_method("CTCarrier", "isoCountryCode", (IMP)hook_carrier_iso, NULL);
        }
    }
    if (!is_system_proc) {
        swizzle_method("NSFileManager", "fileExistsAtPath:", (IMP)hook_fileExistsAtPath, (IMP *)&orig_fileExistsAtPath);
        swizzle_method("NSFileManager", "fileExistsAtPath:isDirectory:", (IMP)hook_fileExistsAtPathIsDir, (IMP *)&orig_fileExistsAtPathIsDir);
        swizzle_method("UIApplication", "canOpenURL:", (IMP)hook_canOpenURL, (IMP *)&orig_canOpenURL);
    }
}

__attribute__((constructor))
static void kiloray_uitree_init(void) {
    FILE *alive = fopen("/tmp/kiloray-uitree.alive", "a");
    if (alive) {
        fprintf(alive, "pid=%d\n", (int)getpid());
        fclose(alive);
    }
    fn_objc_getClass = (Class (*)(const char *))dlsym(RTLD_DEFAULT, "objc_getClass");
    fn_sel_registerName = (SEL (*)(const char *))dlsym(RTLD_DEFAULT, "sel_registerName");
    fn_object_getClassName = (const char *(*)(id))dlsym(RTLD_DEFAULT, "object_getClassName");
    fn_objc_msgSend = dlsym(RTLD_DEFAULT, "objc_msgSend");
    fn_dispatch_async_f = (void (*)(void *, void *, void (*)(void *)))dlsym(RTLD_DEFAULT, "dispatch_async_f");
    sym_main_queue = dlsym(RTLD_DEFAULT, "_dispatch_main_q");
    if (!fn_objc_getClass || !fn_sel_registerName || !fn_objc_msgSend || !fn_dispatch_async_f || !sym_main_queue) {
        return;
    }
    s_respondsToSelector = fn_sel_registerName("respondsToSelector:");
    s_UTF8String = fn_sel_registerName("UTF8String");
    s_sharedApplication = fn_sel_registerName("sharedApplication");
    s_applicationState = fn_sel_registerName("applicationState");
    s_windows = fn_sel_registerName("windows");
    s_count = fn_sel_registerName("count");
    s_objectAtIndex = fn_sel_registerName("objectAtIndex:");
    s_subviews = fn_sel_registerName("subviews");
    s_isHidden = fn_sel_registerName("isHidden");
    s_alpha = fn_sel_registerName("alpha");
    s_bounds = fn_sel_registerName("bounds");
    s_convertRectToView = fn_sel_registerName("convertRect:toView:");
    s_isUserInteractionEnabled = fn_sel_registerName("isUserInteractionEnabled");
    s_accessibilityIdentifier = fn_sel_registerName("accessibilityIdentifier");
    s_accessibilityLabel = fn_sel_registerName("accessibilityLabel");
    s_text = fn_sel_registerName("text");
    s_currentTitle = fn_sel_registerName("currentTitle");
    s_placeholder = fn_sel_registerName("placeholder");
    s_mainBundle = fn_sel_registerName("mainBundle");
    s_bundleIdentifier = fn_sel_registerName("bundleIdentifier");
    s_mainScreen = fn_sel_registerName("mainScreen");
    s_scale = fn_sel_registerName("scale");
    s_icon = fn_sel_registerName("icon");
    s_displayName = fn_sel_registerName("displayName");
    s_title = fn_sel_registerName("title");
    s_accessibilityValue = fn_sel_registerName("accessibilityValue");

    pthread_t tid;
    if (pthread_create(&tid, NULL, watcher_thread, NULL) == 0) {
        pthread_detach(tid);
    }
    kiloray_stealth_init();
}
