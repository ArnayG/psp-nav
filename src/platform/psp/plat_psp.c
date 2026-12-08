/* PSP backend: sceGu/sceGum rendering, sceCtrl input, sceIo files.
 *
 * VRAM layout (2 MB): two 480x272 8888 framebuffers with stride 512 (2 x 544 KB) + one 16-bit depth
 * buffer (272 KB) + the 128x128 8888 minimap render target (64 KB) = 1424 KiB. World material textures
 * use the remaining eDRAM (624 KiB) when they fit. */
#include "hw.h"
#include "draw_account.h"
#include "../../core/prof.h"
#include "../../ui/draw2d.h"
#include "../../data/textures.h"
#include "../../world3d/mesh.h"
#include <pspkernel.h>
#include <psprtc.h>
#include <pspdisplay.h>
#include <pspge.h>
#include <pspctrl.h>
#include <pspgu.h>
#include <pspgum.h>
#include <psputils.h>
#include <psppower.h>
#include <pspiofilemgr.h>
#include <malloc.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

PSP_MODULE_INFO("PSP Nav", PSP_MODULE_USER, 1, 0);
PSP_MAIN_THREAD_ATTR(THREAD_ATTR_USER | THREAD_ATTR_VFPU);
PSP_MAIN_THREAD_NAME("pn_main");
PSP_MAIN_THREAD_PRIORITY(0x20);
PSP_MAIN_THREAD_STACK_SIZE_KB(128);
PSP_HEAP_SIZE_KB(-1);
#ifndef PSP_HEAP_THRESHOLD_SIZE_KB
#define PSP_HEAP_THRESHOLD_SIZE_KB(kb) int sce_newlib_heap_threshold_kb_size = (kb)
#endif
PSP_HEAP_THRESHOLD_SIZE_KB(4096);

#define BUF_W 512
#define FB_SIZE (BUF_W * SCR_H * 4)
#define ZB_SIZE (BUF_W * SCR_H * 2)
#define TGT_OFF (2 * FB_SIZE + ZB_SIZE)                 /* minimap render target (r_target_begin) */
#define TGT_SIZE (R_TARGET_SIZE * R_TARGET_SIZE * 4)
#define LIST_BYTES (1536 * 1024)
#define LIST_RESERVE (96 * 1024)   /* reserve for target restore and list termination */
#define MAX_DRAW 65535             /* GE vertex count per draw call is 16-bit */
#define DRAW_COMMAND_BYTES 256    /* worst-case GUM matrix upload, draw and list-copy jump */

static unsigned int __attribute__((aligned(64))) g_list[LIST_BYTES / 4];
static uint32_t __attribute__((aligned(16))) g_font[128 * 64];
static int g_font_ok, g_frame;
static unsigned list_high, dropped_draws;
static unsigned submitted[4], frame_bands[3];   /* vertices by byte stride, frames by vblank band */
static uint32_t world_light = UINT32_MAX;
static int g_running = 1;
static PntxSet g_materials;
static int g_material_active, g_uv_scaled;
static uint32_t g_prev_held;
static int reset_input, diagnostics, diagnostic_release, verbose_hw, gu_ok;
static const char *loading_message;
static unsigned loading_step;
static double loading_next;
static unsigned g_draw_off;
static unsigned file_epoch, serviced_epoch;
static PntxSet g_material_source;
static unsigned g_vram_used;
static char boot_dir[176] = "ms0:/PSP/GAME/PSPNAV/";
static char log_path[192] = "ms0:/PSP/GAME/PSPNAV/log.txt";
static void auto_load(void);
static uint32_t auto_buttons(void);
static double g_t_begin, g_t_end;   /* profiler: last plat_frame_begin / plat_frame_end return */
static int g_perf_every;            /* autotest 'perf N': log profiler stats every N frames */
static void collect_capture(int wait);
static void autotest_tick(void);
static int autotest_enabled(void);

static int cb_stop, home_requested, sleeping, power_suspended;
static SceUID callback_thread = -1, callback_wake = -1, callback_ready = -1;
static int cb_home_id, cb_home_result, cb_power_id, cb_power_slot;
static unsigned pre_heap_total, pre_heap_largest, heap_peak;

void *__real__sbrk(ptrdiff_t increment);
void *__wrap__sbrk(ptrdiff_t increment) {
    if (!pre_heap_total) {
        pre_heap_total = sceKernelTotalFreeMemSize();
        pre_heap_largest = sceKernelMaxFreeMemSize();
    }
    return __real__sbrk(increment);
}

int psp_low_memory(void) {
    return pre_heap_largest && pre_heap_largest < (30u << 20);
}

static unsigned heap_used(void) {
    struct mallinfo m = mallinfo();
    unsigned used = m.uordblks;
    if (used > heap_peak) heap_peak = used;
    return used;
}

void psp_memory_log(const char *stage) {
    struct mallinfo m = mallinfo();
    unsigned used = m.uordblks;
    if (used > heap_peak) heap_peak = used;
    plat_log("memory %s: partition free %u largest %u, heap used %u arena free %u observed peak %u",
             stage, (unsigned)sceKernelTotalFreeMemSize(), (unsigned)sceKernelMaxFreeMemSize(),
             used, (unsigned)m.fordblks, heap_peak);
}

static int exit_cb(int a, int b, void *c) {
    (void)a; (void)b; (void)c;
    __atomic_store_n(&home_requested, 1, __ATOMIC_RELEASE);
    sceKernelSignalSema(callback_wake, 1);
    return 0;
}

static int power_cb(int a, int flags, void *c) {
    (void)a; (void)c;
    if (flags & (PSP_POWER_CB_SUSPENDING | PSP_POWER_CB_STANDBY))
        __atomic_store_n(&power_suspended, 1, __ATOMIC_RELEASE);
    if ((flags & PSP_POWER_CB_RESUME_COMPLETE) && psp_power_suspended()) {
        unsigned epoch = __atomic_load_n(&file_epoch, __ATOMIC_RELAXED);
        __atomic_store_n(&file_epoch, epoch + 1, __ATOMIC_RELEASE);
        __atomic_store_n(&power_suspended, 0, __ATOMIC_RELEASE);
    }
    return 0;
}

static int cb_thread(SceSize args, void *argp) {
    (void)args; (void)argp;
    cb_home_id = sceKernelCreateCallback("pn_home", exit_cb, NULL);
    cb_home_result = cb_home_id < 0 ? cb_home_id : sceKernelRegisterExitCallback(cb_home_id);
    cb_power_id = sceKernelCreateCallback("pn_power", power_cb, NULL);
    cb_power_slot = cb_power_id < 0 ? cb_power_id : scePowerRegisterCallback(-1, cb_power_id);
    sceKernelSignalSema(callback_ready, 1);
    while (!__atomic_load_n(&cb_stop, __ATOMIC_ACQUIRE)) {
        SceUInt limit = 6000000;
        int exiting = __atomic_load_n(&home_requested, __ATOMIC_ACQUIRE);
        int wait = sceKernelWaitSemaCB(callback_wake, 1, exiting ? &limit : NULL);
        if (wait < 0 && exiting && !__atomic_load_n(&cb_stop, __ATOMIC_ACQUIRE))
            sceKernelExitGame();   /* Last resort if a firmware call prevents cooperative shutdown. */
    }
    if (cb_power_slot >= 0) scePowerUnregisterCallback(cb_power_slot);
    if (cb_power_id >= 0) sceKernelDeleteCallback(cb_power_id);
    if (cb_home_id >= 0) sceKernelDeleteCallback(cb_home_id);
    return 0;
}

static int write_bytes(SceUID fd, const void *data, size_t size) {
    const char *p = data;
    while (size) {
        int wrote = sceIoWrite(fd, p, (SceSize)size);
        if (wrote <= 0) return wrote < 0 ? wrote : -1;
        p += wrote;
        size -= wrote;
    }
    return 0;
}

enum { LOG_CAP = 16384, ERROR_ROWS = 5 };
static PspIoJob log_job;
static char log_queue[LOG_CAP], log_batch[LOG_CAP];
static size_t log_size, batch_size;
static unsigned log_drops;
static int log_result, last_log_result;
static char last_errors[ERROR_ROWS][58];
static unsigned error_count;

static void log_append(const char *buf, int n) {
    if ((size_t)n > sizeof(log_queue) - log_size) { log_drops++; return; }
    memcpy(log_queue + log_size, buf, n);
    log_size += n;
}

static void write_log(void *arg) {
    (void)arg;
    SceUID fd = sceIoOpen(log_path, PSP_O_WRONLY | PSP_O_CREAT | PSP_O_APPEND, 0666);
    log_result = fd;
    if (fd >= 0) {
        log_result = write_bytes(fd, log_batch, batch_size);
        int closed = sceIoClose(fd);
        if (!log_result) log_result = closed;
    }
}

static void flush_log(int wait) {
    if (!psp_io_collect(&log_job, wait)) return;
    if (log_result < 0) last_log_result = log_result;
    if (!log_size) return;
    memcpy(log_batch, log_queue, log_size);
    batch_size = log_size;
    if (psp_io_submit(&log_job, write_log, NULL) != 0) return;
    log_size = 0;
    if (wait) {
        psp_io_collect(&log_job, 1);
        if (log_result < 0) last_log_result = log_result;
    }
}

void plat_log(const char *fmt, ...) {
    char buf[256];
    if (!strcmp(fmt, "config: %s missing, using defaults")) fmt = "config unavailable, using defaults";
    else if (!strcmp(fmt, "gfx: missing or invalid texture set %s")) fmt = "gfx: missing or invalid texture set";
    else if (!strcmp(fmt, "PSP Nav (%s), data dir: %s")) fmt = "PSP Nav (psp)";
    else if (!strncmp(fmt, "data: %s ", 9)) return;
    if (!strncmp(fmt, "campus: zone", 12) || !strncmp(fmt, "drive: got out", 14) ||
        !strncmp(fmt, "grapple:", 8) || !strncmp(fmt, "campus: on a roof", 17) ||
        !strncmp(fmt, "sim: route", 10) || !strncmp(fmt, "travel: %s ->", 13) ||
        !strncmp(fmt, "drive: %s at", 12) || !strncmp(fmt, "landmark popup:", 15) ||
        !strncmp(fmt, "drive: impact", 13) || !strncmp(fmt, "gps sim:", 8) ||
        !strcmp(fmt, "campus: %s") || !strcmp(fmt, "drive: %s: %s") ||
        !strcmp(fmt, "error: %s") || !strncmp(fmt, "tile %d", 7) ||
        !strncmp(fmt, "chunk %d", 8)) return;
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(buf, sizeof(buf) - 1, fmt, ap);
    va_end(ap);
    if (n < 0) return;
    if (n > (int)sizeof(buf) - 2) n = sizeof(buf) - 2;
    if (strstr(buf, "private/")) return;
    buf[n++] = '\n';
    log_append(buf, n);
}

void psp_hw_error(const char *operation, int result) {
    if (result >= 0) return;
    char *line = last_errors[error_count++ % ERROR_ROWS];
    snprintf(line, sizeof(last_errors[0]), "%.43s %08x", operation, (unsigned)result);
    plat_log("hardware error: %s", line);
}

void psp_boot_options(const char *argv0, int show) {
    char dir[sizeof(boot_dir)];
    /* A bare or relative argv[0] is common in loaders. Keep the standard install as fallback. */
    if (argv0 && strstr(argv0, ":/")) {
        plat_exe_dir(argv0, dir, sizeof(dir));
        if (strlen(dir) + strlen("log.txt") < sizeof(log_path)) {
            strcpy(boot_dir, dir);
            snprintf(log_path, sizeof(log_path), "%slog.txt", boot_dir);
        }
    }
    diagnostics = show;
}

const char *plat_name(void) { return "psp"; }

static void init_gu(void) {
    g_draw_off = 0;
    g_material_active = 0;
    g_uv_scaled = -1;
    world_light = UINT32_MAX;
    sceGuInit();
    sceGuCallMode(GU_CALL_NORMAL);
    sceGuStart(GU_DIRECT, g_list);
    sceGuDrawBuffer(GU_PSM_8888, (void *)0, BUF_W);
    sceGuDispBuffer(SCR_W, SCR_H, (void *)FB_SIZE, BUF_W);
    sceGuDepthBuffer((void *)(FB_SIZE * 2), BUF_W);
    sceGuOffset(2048 - (SCR_W / 2), 2048 - (SCR_H / 2));
    sceGuViewport(2048, 2048, SCR_W, SCR_H);
    sceGuDepthRange(65535, 0);           /* GU convention: near = 65535, far = 0 */
    sceGuDepthFunc(GU_GEQUAL);
    sceGuClearDepth(0);
    sceGuScissor(0, 0, SCR_W, SCR_H);
    sceGuEnable(GU_SCISSOR_TEST);
    sceGuEnable(GU_CLIP_PLANES);
    sceGuDisable(GU_DEPTH_TEST);
    sceGuDisable(GU_CULL_FACE);
    sceGuFrontFace(GU_CW);               /* GU flips Y in the viewport, so GL-CCW faces arrive CW */
    sceGuShadeModel(GU_SMOOTH);
    sceGuColorMaterial(GU_AMBIENT);      /* vertex colour supplies material ambient */
    sceGuModelColor(0, 0, 0, 0);         /* no emission or per-light terms */
    sceGuDisable(GU_LIGHTING);
    sceGuDisable(GU_TEXTURE_2D);
    sceGuBlendFunc(GU_ADD, GU_SRC_ALPHA, GU_ONE_MINUS_SRC_ALPHA, 0, 0);
    sceGuTexFunc(GU_TFX_MODULATE, GU_TCC_RGBA);
    sceGuTexFilter(GU_NEAREST, GU_NEAREST);
    sceGuTexWrap(GU_CLAMP, GU_CLAMP);
    sceGuTexScale(1.0f, 1.0f);
    sceGuTexOffset(0.0f, 0.0f);
    sceGuFinish();
    sceGuSync(0, 0);
    sceDisplayWaitVblankStart();
    sceGuDisplay(GU_TRUE);

    sceGumMatrixMode(GU_PROJECTION); sceGumLoadIdentity();
    sceGumMatrixMode(GU_VIEW); sceGumLoadIdentity();
    r_set_model(NULL);
}

int plat_init(const PlatOpts *o) {
    (void)o;
    SceUID fd = sceIoOpen(log_path, PSP_O_WRONLY | PSP_O_CREAT | PSP_O_TRUNC, 0666);
    if (fd >= 0) sceIoClose(fd);
    else last_log_result = fd;
    plat_log("boot: PSP Nav start");
    plat_log("memory before heap: total %u largest %u, reserve 4096 KiB%s",
             pre_heap_total, pre_heap_largest, psp_low_memory() ? " (reduced profile)" : "");
    callback_wake = sceKernelCreateSema("pn_cb_wake", 0, 0, 1, NULL);
    if (callback_wake >= 0) callback_ready = sceKernelCreateSema("pn_cb_ready", 0, 0, 1, NULL);
    if (callback_ready >= 0)
        callback_thread = sceKernelCreateThread("pn_cb", cb_thread, 0x11, 8 * 1024, PSP_THREAD_ATTR_USER, NULL);
    int started = callback_wake < 0 ? callback_wake :
                  callback_ready < 0 ? callback_ready :
                  callback_thread < 0 ? callback_thread : sceKernelStartThread(callback_thread, 0, NULL);
    plat_log("callbacks: thread %08x start %08x", (unsigned)callback_thread, (unsigned)started);
    psp_hw_error("callback thread start", started);
    if (started < 0 && callback_thread >= 0) { sceKernelDeleteThread(callback_thread); callback_thread = -1; }
    if (started >= 0) {
        SceUInt timeout = 500000;
        int ready = sceKernelWaitSema(callback_ready, 1, &timeout);
        psp_hw_error("callback setup wait", ready);
        if (ready >= 0) {
            plat_log("callbacks: HOME %08x register %08x power %08x slot %08x",
                     (unsigned)cb_home_id, (unsigned)cb_home_result, (unsigned)cb_power_id, (unsigned)cb_power_slot);
            psp_hw_error("HOME callback register", cb_home_result);
            psp_hw_error("power callback register", cb_power_slot);
        }
    }
    int io = psp_io_start();
    psp_hw_error("I/O worker start", io);
    sceCtrlSetSamplingCycle(0);
    sceCtrlSetSamplingMode(PSP_CTRL_MODE_ANALOG);

    unsigned edram = sceGeEdramGetSize();
    plat_log("VRAM: base %08x size %u, fb 0/%06x depth %06x target %06x textures %06x",
             (unsigned)(uintptr_t)sceGeEdramGetAddr(), edram, FB_SIZE, 2 * FB_SIZE, TGT_OFF, TGT_OFF + TGT_SIZE);
    plat_log("clocks: CPU %d MHz bus %d MHz", scePowerGetCpuClockFrequencyInt(), scePowerGetBusClockFrequencyInt());
    psp_memory_log("boot");
    if (!sceGeEdramGetAddr() || edram < TGT_OFF + TGT_SIZE || io < 0) {
        plat_log("boot: renderer or I/O initialization failed");
        if (io < 0 && log_size) {
            memcpy(log_batch, log_queue, log_size);
            batch_size = log_size;
            write_log(NULL);
            log_size = 0;
        }
        plat_shutdown();
        return -1;
    }
    flush_log(1);
    init_gu();
    gu_ok = 1;
    SceCtrlData pad;
    if (sceCtrlPeekBufferPositive(&pad, 1) > 0 &&
        (pad.Buttons & (PSP_CTRL_SELECT | PSP_CTRL_START)) == (PSP_CTRL_SELECT | PSP_CTRL_START))
        diagnostics = 1;
    verbose_hw = diagnostics;
    auto_load();
    flush_log(1);
    return 0;
}

void plat_shutdown(void) {
    collect_capture(1);
    if (gu_ok) {
        sceGuSync(0, 0);
        sceGuTerm();
    }
    if (callback_thread >= 0) {
        __atomic_store_n(&cb_stop, 1, __ATOMIC_RELEASE);
        sceKernelSignalSema(callback_wake, 1);
        SceUInt timeout = 500000;
        int result = sceKernelWaitThreadEnd(callback_thread, &timeout);
        if (result >= 0) {
            sceKernelDeleteThread(callback_thread);
            sceKernelDeleteSema(callback_wake);
            sceKernelDeleteSema(callback_ready);
        } else psp_hw_error("callback thread join", result);
    } else {
        if (callback_wake >= 0) sceKernelDeleteSema(callback_wake);
        if (callback_ready >= 0) sceKernelDeleteSema(callback_ready);
    }
    plat_log("shutdown: complete (dropped log lines %u)", log_drops);
    psp_io_pause(0);
    flush_log(1);
    psp_io_stop();
    sceKernelExitGame();
}

int plat_running(void) {
    return __atomic_load_n(&g_running, __ATOMIC_ACQUIRE) && !__atomic_load_n(&home_requested, __ATOMIC_ACQUIRE);
}
void plat_request_quit(void) { __atomic_store_n(&g_running, 0, __ATOMIC_RELEASE); }
int psp_power_suspended(void) { return __atomic_load_n(&power_suspended, __ATOMIC_ACQUIRE); }

int psp_service(void) {
    if (!plat_running()) return -1;
    int suspended = psp_power_suspended();
    unsigned epoch = __atomic_load_n(&file_epoch, __ATOMIC_ACQUIRE);
    if (!sleeping && (suspended || epoch != serviced_epoch)) {
        sleeping = 1;
        psp_io_pause(1);
        psp_audio_service(1);
        plat_log("power: suspend");
    }
    if (suspended) { sceKernelDelayThread(10000); return -1; }
    if (epoch != serviced_epoch) {
        /* Descriptors reopen lazily on their next offset read, including retries after an interrupted read. */
        sleeping = 0;
        serviced_epoch = epoch;
        psp_io_pause(0);
        psp_audio_service(0);
        sceGuSync(0, 0);
        sceGuTerm();
        init_gu();
        if (g_font_ok) plat_cache_flush(g_font, sizeof(g_font));
        if (g_material_source.material[1].levels || g_vram_used) r_materials_upload(&g_material_source);
        reset_input = 1;
        g_frame++;  /* Break the renderer's consecutive-frame adaptive sampling window. */
        g_t_end = 0;
        prof_reset();
        plat_log("power: resumed");
        psp_memory_log("resume");
        return 1;
    }
    psp_audio_service(0);
    return 0;
}

int64_t plat_utc_time(void) {
    const uint64_t unix_epoch = UINT64_C(62135596800000000);
    u64 tick;
    if (sceRtcGetCurrentTick(&tick) < 0 || tick < unix_epoch) return -1;
    return (int64_t)((tick - unix_epoch) / UINT64_C(1000000));
}
int plat_local_time(int *hour, int *minute) {
    ScePspDateTime t;
    if (sceRtcGetCurrentClockLocalTime(&t) < 0) return -1;
    *hour = t.hour;
    *minute = t.minute;
    return 0;
}
double plat_time(void) { return (double)sceKernelGetSystemTimeWide() / 1000000.0; }
void plat_inject_buttons(uint32_t held) { (void)held; }
static int g_stick_on;
static float g_stick_x, g_stick_y;
void plat_inject_stick(int active, float ax, float ay) { g_stick_on = active; g_stick_x = ax; g_stick_y = ay; }
static int auto_stick(float *ax, float *ay);
int plat_frame_index(void) { return g_frame; }

static float axis(unsigned char v) {
    float f = ((int)v - 128) / 127.0f;
    if (f > -0.25f && f < 0.25f) return 0;   /* PSP sticks drift; generous deadzone */
    f = f > 0 ? (f - 0.25f) / 0.75f : (f + 0.25f) / 0.75f;
    return f < -1 ? -1 : f > 1 ? 1 : f;
}

void plat_poll_input(Input *in) {
    SceCtrlData pad;
    uint32_t h = 0;
    memset(&pad, 0, sizeof(pad));
    sceCtrlPeekBufferPositive(&pad, 1);
    if (pad.Buttons & PSP_CTRL_UP) h |= BTN_UP;
    if (pad.Buttons & PSP_CTRL_DOWN) h |= BTN_DOWN;
    if (pad.Buttons & PSP_CTRL_LEFT) h |= BTN_LEFT;
    if (pad.Buttons & PSP_CTRL_RIGHT) h |= BTN_RIGHT;
    if (pad.Buttons & PSP_CTRL_CROSS) h |= BTN_CROSS;
    if (pad.Buttons & PSP_CTRL_CIRCLE) h |= BTN_CIRCLE;
    if (pad.Buttons & PSP_CTRL_SQUARE) h |= BTN_SQUARE;
    if (pad.Buttons & PSP_CTRL_TRIANGLE) h |= BTN_TRIANGLE;
    if (pad.Buttons & PSP_CTRL_LTRIGGER) h |= BTN_L;
    if (pad.Buttons & PSP_CTRL_RTRIGGER) h |= BTN_R;
    if (pad.Buttons & PSP_CTRL_START) h |= BTN_START;
    if (pad.Buttons & PSP_CTRL_SELECT) h |= BTN_SELECT;
    h |= auto_buttons();
    if (reset_input) { g_prev_held = h; reset_input = 0; }
    in->held = h;
    in->pressed = prof_check_toggle(h, h & ~g_prev_held);
    in->released = g_prev_held & ~h;
    g_prev_held = h;
    in->ax = axis(pad.Lx);
    in->ay = axis(pad.Ly);
    if (g_stick_on) { in->ax = g_stick_x; in->ay = g_stick_y; }
    auto_stick(&in->ax, &in->ay);
}

/* ---- memory / files ---- */
void *plat_alloc_aligned(size_t size) {
    if (size > SIZE_MAX - 63) return NULL;
    return memalign(64, size ? (size + 63) & ~(size_t)63 : 64);
}
void plat_free_aligned(void *p) { free(p); }
void plat_cache_flush(const void *p, size_t size) {
    if (p && size) sceKernelDcacheWritebackRange(p, (unsigned int)size);
}

static int has_suffix(const char *path, const char *suffix) {
    size_t n = strlen(path), len = strlen(suffix);
    return n >= len && !strcmp(path + n - len, suffix);
}

typedef struct {
    const char *path;
    size_t limit, size;
    void *data;
    const char *operation;
    int error;
} WholeFile;

static void load_whole_file_once(WholeFile *file) {
    const char *path = file->path;
    char backup[256];
    if (!plat_running()) return;
    unsigned epoch = __atomic_load_n(&file_epoch, __ATOMIC_ACQUIRE);
    SceUID fd = sceIoOpen(path, PSP_O_RDONLY, 0);
    if (fd < 0 && strlen(path) + 4 < sizeof(backup)) {
        snprintf(backup, sizeof(backup), "%s.bak", path);
        fd = sceIoOpen(backup, PSP_O_RDONLY, 0);
    }
    if (fd < 0) return;
    SceOff n = sceIoLseek(fd, 0, PSP_SEEK_END);
    if (n < 0 || n > (SceOff)file->limit || sceIoLseek(fd, 0, PSP_SEEK_SET) != 0) {
        file->operation = "asset size or seek";
        file->error = -1;
        sceIoClose(fd);
        return;
    }
    char *buf = plat_alloc_aligned((size_t)n + 1);
    if (!buf) {
        file->operation = "out of memory loading asset";
        file->error = -1;
    }
    int read = buf && n > 0 ? sceIoRead(fd, buf, (SceSize)n) : 0;
    if (buf && read != (int)n) {
        free(buf);
        buf = NULL;
        file->operation = "asset read";
        file->error = read < 0 ? read : -1;
    }
    sceIoClose(fd);
    if (!buf) return;
    if (epoch != __atomic_load_n(&file_epoch, __ATOMIC_ACQUIRE) || psp_power_suspended()) {
        free(buf);
        file->operation = "asset read interrupted by suspend";
        file->error = -1;
        return;
    }
    buf[n] = 0;
    file->data = buf;
    file->size = (size_t)n;
}

static void load_whole_file(void *arg) {
    WholeFile *file = arg;
    unsigned epoch = __atomic_load_n(&file_epoch, __ATOMIC_ACQUIRE);
    load_whole_file_once(file);
    if (!file->data && plat_running()) {
        while (plat_running() && psp_power_suspended()) sceKernelDelayThread(10000);
        if (epoch != __atomic_load_n(&file_epoch, __ATOMIC_ACQUIRE)) {
            file->error = 0;
            load_whole_file_once(file);
        }
    }
}

void *psp_load_bounded(const char *path, size_t *size_out, size_t limit) {
    if (!plat_running()) return NULL;
    WholeFile file = { .path = path, .limit = limit };
    PspIoJob job = {0};
    if (psp_io_submit(&job, load_whole_file, &file) != 0) return NULL;
    psp_io_collect(&job, 1);
    if (file.error < 0) psp_hw_error(file.operation, file.error);
    if (file.data && size_out) *size_out = file.size;
    return file.data;
}

void *plat_load_file(const char *path, size_t *size_out) {
    size_t limit = 8u << 20;
    if (has_suffix(path, "/world.bin") || has_suffix(path, "/conus.bin")) limit = 300000;
    if (has_suffix(path, ".pnmd")) limit = psp_low_memory() ? 256u << 10 : 1u << 20;
    return psp_load_bounded(path, size_out, limit);
}

int plat_mkdir(const char *path) {
    SceUID d = sceIoDopen(path);
    if (d >= 0) { sceIoDclose(d); return 0; }
    return sceIoMkdir(path, 0777) < 0 ? -1 : 0;
}

static int replace_file(const char *path, const void *data, size_t size) {
    char temp[256], backup[256];
    SceIoStat stat;
    if (strlen(path) + 4 >= sizeof(temp)) return -1;
    snprintf(temp, sizeof(temp), "%s.tmp", path);
    snprintf(backup, sizeof(backup), "%s.bak", path);
    SceUID fd = sceIoOpen(temp, PSP_O_WRONLY | PSP_O_CREAT | PSP_O_TRUNC, 0666);
    int result = fd;
    if (fd >= 0) {
        result = write_bytes(fd, data, size);
        int closed = sceIoClose(fd);
        if (result == 0) result = closed;
    }
    if (result == 0 && sceIoGetstat(path, &stat) >= 0) {
        sceIoRemove(backup);
        result = sceIoRename(path, backup);
    }
    if (result == 0) result = sceIoRename(temp, path);
    if (result >= 0) return 0;
    if (sceIoGetstat(path, &stat) < 0) sceIoRename(backup, path);
    sceIoRemove(temp);
    return result;
}

typedef struct {
    const char *path;
    const void *data;
    size_t size;
    int result;
} FileWrite;

static void write_save(void *arg) {
    FileWrite *write = arg;
    write->result = replace_file(write->path, write->data, write->size);
}

int plat_write_file(const char *path, const void *data, size_t size) {
    FileWrite write = { path, data, size, -1 };
    PspIoJob job = {0};
    if (psp_io_submit(&job, write_save, &write) != 0) return -1;
    psp_io_collect(&job, 1);
    psp_hw_error("save file", write.result);
    return write.result < 0 ? -1 : 0;
}

enum { FILE_LIMIT = 16, READ_RETRIES = 2 };
static unsigned open_files;
static unsigned file_count_change(int delta) {
    /* Only main and the worker modify this count. Do not hold interrupts across I/O. */
    int intr = sceKernelCpuSuspendIntr();
    unsigned count = __atomic_load_n(&open_files, __ATOMIC_RELAXED) + delta;
    __atomic_store_n(&open_files, count, __ATOMIC_RELAXED);
    sceKernelCpuResumeIntr(intr);
    return count;
}
struct PlatFile {
    SceUID fd;
    unsigned epoch;
    PspIoJob job;
    int pending, result, error;
    uint32_t offset, size;
    void *dst;
    void (*complete)(void *);
    void *complete_arg;
    unsigned seek_us, read_us;
    char path[];
};

static int reopen(PlatFile *f) {
    if (f->fd >= 0) sceIoClose(f->fd);
    f->epoch = __atomic_load_n(&file_epoch, __ATOMIC_ACQUIRE);
    f->fd = sceIoOpen(f->path, PSP_O_RDONLY, 0);
    return f->fd;
}

PlatFile *plat_fopen(const char *path) {
    if (file_count_change(1) > FILE_LIMIT) {
        file_count_change(-1);
        return NULL;
    }
    size_t len = strlen(path) + 1;
    PlatFile *f = calloc(1, sizeof(*f) + len);
    if (f) {
        f->fd = -1;
        memcpy(f->path, path, len);
        if (reopen(f) >= 0) return f;
        free(f);
    }
    file_count_change(-1);
    return NULL;
}

static int read_at(PlatFile *f, uint32_t offset, void *dst, uint32_t size, int worker_read) {
    int result = -1;
    for (int attempt = 0; attempt <= READ_RETRIES; attempt++) {
        if (!plat_running()) return -1;
        while (plat_running() && psp_power_suspended()) sceKernelDelayThread(10000);
        if (f->fd < 0 || f->epoch != __atomic_load_n(&file_epoch, __ATOMIC_ACQUIRE)) {
            result = reopen(f);
            if (result < 0) goto retry;
        }
        u64 start = sceKernelGetSystemTimeWide();
        SceOff pos = sceIoLseek(f->fd, (SceOff)offset, PSP_SEEK_SET);
        u64 seek_end = sceKernelGetSystemTimeWide();
        if (worker_read) f->seek_us += (unsigned)(seek_end - start);
        if (pos != (SceOff)offset) { result = pos < 0 ? (int)pos : -1; goto retry; }

        /* Worker buffers have exclusive padded cache lines. The sync driver call writes the
         * cached user buffer. Invalidate before the read to discard any old dirty contents. */
        if (worker_read) sceKernelDcacheWritebackInvalidateRange(dst, (size + 63u) & ~63u);
        u64 read_start = sceKernelGetSystemTimeWide();
        result = sceIoRead(f->fd, dst, size);
        if (worker_read) f->read_us += (unsigned)(sceKernelGetSystemTimeWide() - read_start);
        if (result == (int)size && !psp_power_suspended() &&
            f->epoch == __atomic_load_n(&file_epoch, __ATOMIC_ACQUIRE)) return result;
        if (result == (int)size) result = -1;
    retry:
        if (f->fd >= 0) { sceIoClose(f->fd); f->fd = -1; }
        if (attempt < READ_RETRIES && worker_read) sceKernelDelayThread(5000u << attempt);
    }
    return result;
}

int psp_worker_read(PlatFile *f, uint32_t offset, void *dst, uint32_t size) {
    f->seek_us = f->read_us = 0;
    return read_at(f, offset, dst, size, 1);
}

static void file_read_job(void *arg) {
    PlatFile *f = arg;
    f->seek_us = f->read_us = 0;
    f->result = read_at(f, f->offset, f->dst, f->size, 1);
    if (f->result == (int)f->size && f->complete && plat_running()) f->complete(f->complete_arg);
}

int psp_file_busy(const PlatFile *f) { return f && f->pending; }

uint32_t psp_file_size(PlatFile *f) {
    if (!f || f->fd < 0 || f->pending) return 0;
    SceOff length = sceIoLseek(f->fd, 0, PSP_SEEK_END);
    if (length <= 0) return 0;
    return length > UINT32_MAX ? UINT32_MAX : (uint32_t)length;
}

int plat_fread_poll(PlatFile *f, int wait) {
    if (!f || !f->pending) return -1;
    if (!psp_io_collect(&f->job, wait)) return -2;
    f->pending = 0;
    int error = f->result == (int)f->size ? 0 : f->result < 0 ? f->result : -1;
    if (error != f->error) psp_hw_error("Memory Stick read", error);
    f->error = error;
    if (verbose_hw && f->seek_us + f->read_us > 20000)
        plat_log("I/O: seek %u us read %u us, %u bytes", f->seek_us, f->read_us, f->size);
    return f->result < 0 ? -1 : f->result;
}

int psp_read_then(PlatFile *f, uint32_t offset, void *dst, uint32_t size,
                  void (*complete)(void *), void *arg) {
    if (!f || f->pending || !plat_running() || !dst || ((uintptr_t)dst & 63) ||
        !size || size > (4u << 20)) return -1;
    f->offset = offset;
    f->dst = dst;
    f->size = size;
    f->complete = complete;
    f->complete_arg = arg;
    if (psp_io_submit(&f->job, file_read_job, f) != 0) return -1;
    f->pending = 1;
    return 0;
}

int plat_fread_async(PlatFile *f, uint32_t offset, void *dst, uint32_t size) {
    return psp_read_then(f, offset, dst, size, NULL, NULL);
}

int plat_fread_at(PlatFile *f, uint32_t offset, void *dst, uint32_t size) {
    if (!f || !plat_running()) return -1;
    if (f->pending) return -1;
    return read_at(f, offset, dst, size, 0);
}
void plat_fclose(PlatFile *f) {
    if (!f) return;
    if (f->pending) plat_fread_poll(f, 1);
    if (f->fd >= 0) sceIoClose(f->fd);
    file_count_change(-1);
    free(f);
}
void plat_exe_dir(const char *argv0, char *out, size_t n) {
    const char *slash = argv0 ? strrchr(argv0, '/') : NULL;
    size_t len;
    if (!slash && argv0) slash = strrchr(argv0, ':');  /* "ms0:EBOOT.PBP" */
    len = slash ? (size_t)(slash - argv0 + 1) : 0;
    if (len >= n) len = n - 1;
    if (len) memcpy(out, argv0, len);
    out[len] = 0;
}

static void present_unmeasured(void) {
    sceGuFinish();
    sceGuSync(0, 0);
    sceDisplayWaitVblankStart();
    g_draw_off = (unsigned)(uintptr_t)sceGuSwapBuffers();
    g_t_end = 0;
}

void psp_loading(const char *message) {
    loading_message = message;
    loading_step = 0;
    loading_next = 0;
    psp_loading_tick();
}

void psp_loading_tick(void) {
    if (!loading_message || !gu_ok || !plat_running() || psp_power_suspended() ||
        serviced_epoch != __atomic_load_n(&file_epoch, __ATOMIC_ACQUIRE)) return;
    double now = plat_time();
    if (now < loading_next) return;
    loading_next = now + 0.125;
    plat_frame_begin(0xff211b13);
    d2_begin();
    d2_text_center(SCR_W / 2, SCR_H / 2, loading_message, 0xffe6dcc4, 2);
    for (unsigned i = 0; i < 4; i++)
        d2_rect(SCR_W / 2 - 18 + 10 * i, SCR_H / 2 + 24, 6, 6,
                i == loading_step % 4 ? 0xffe6dcc4 : 0xff655344);
    loading_step++;
    d2_flush();
    present_unmeasured();
    prof_reset();
}

int psp_diagnostics(const Input *in) {
    static SceUID ids[64];
    static int count, page, refresh;
    uint32_t combo = BTN_START | BTN_SELECT;
    if (!diagnostics && (in->held & combo) == combo && (in->pressed & combo)) {
        diagnostics = verbose_hw = 1;
        diagnostic_release = 0;
        refresh = 0;
    }
    if (!diagnostics) return 0;
    if (!(in->held & (BTN_START | BTN_SELECT))) diagnostic_release = 1;
    if (diagnostic_release && (in->pressed & BTN_CROSS)) {
        diagnostics = 0;
        reset_input = 1;
        return 1;
    }
    if (in->pressed & BTN_UP && page > 0) page--;
    if (in->pressed & BTN_DOWN && (page + 1) * 8 < count) page++;
    if (refresh++ % 30 == 0) {
        int result = sceKernelGetThreadmanIdList(SCE_KERNEL_TMID_Thread, ids,
                                                sizeof(ids) / sizeof(ids[0]), &count);
        if (result < 0) count = 0;
        if (count > (int)(sizeof(ids) / sizeof(ids[0]))) count = sizeof(ids) / sizeof(ids[0]);
        if (refresh == 1) {
            psp_memory_log("diagnostics");
            for (int i = 0; i < count; i++) {
                SceKernelThreadInfo info = { .size = sizeof(info) };
                if (sceKernelReferThreadStatus(ids[i], &info) >= 0 && !strncmp(info.name, "pn_", 3))
                    plat_log("thread %08x %s pri %02x stack %d free %d", (unsigned)ids[i],
                             info.name, info.currentPriority, info.stackSize, sceKernelGetThreadStackFreeSize(ids[i]));
            }
        }
    }
    char line[96];
    struct mallinfo heap = mallinfo();
    unsigned used = (unsigned)heap.uordblks / 1024;
    plat_frame_begin(0xff211b13);
    d2_begin();
    d2_text(10, 9, "PSP Nav hardware diagnostics", 0xffe6dcc4, 2);
    snprintf(line, sizeof(line), "Partition free %uK  largest %uK  pre-heap %uK",
             (unsigned)sceKernelTotalFreeMemSize() / 1024, (unsigned)sceKernelMaxFreeMemSize() / 1024,
             pre_heap_largest / 1024);
    d2_text(10, 31, line, 0xffffffff, 1);
    snprintf(line, sizeof(line), "Heap used %uK peak %uK arena free %uK FDs %u",
             used, heap_peak / 1024, (unsigned)heap.fordblks / 1024,
             __atomic_load_n(&open_files, __ATOMIC_RELAXED));
    d2_text(10, 43, line, 0xffffffff, 1);
    snprintf(line, sizeof(line), "VRAM %uK  FB 0/%x Z %x minimap %x",
             sceGeEdramGetSize() / 1024, FB_SIZE, 2 * FB_SIZE, TGT_OFF);
    d2_text(10, 55, line, 0xffffffff, 1);
    snprintf(line, sizeof(line), "Tex %x..%x  Log %08x  Drops %u", TGT_OFF + TGT_SIZE,
             g_vram_used ? g_vram_used : TGT_OFF + TGT_SIZE, (unsigned)last_log_result, log_drops);
    d2_text(10, 67, line, 0xffffffff, 1);
    psp_gps_diagnostics(line, sizeof(line));
    d2_text(10, 79, line, 0xffffffff, 1);
    snprintf(line, sizeof(line), "Threads %d  page %d  (priority, stack/free bytes)", count, page + 1);
    d2_text(10, 96, line, 0xffe6dcc4, 1);
    for (int i = page * 8; i < count && i < (page + 1) * 8; i++) {
        SceKernelThreadInfo info = { .size = sizeof(info) };
        if (sceKernelReferThreadStatus(ids[i], &info) < 0) continue;
        snprintf(line, sizeof(line), "%08x %-24.24s %02x  %d/%d", (unsigned)ids[i], info.name,
                 info.currentPriority, info.stackSize, sceKernelGetThreadStackFreeSize(ids[i]));
        d2_text(10, 109 + 10 * (i % 8), line, 0xffffffff, 1);
    }
    d2_text(10, 193, "Recent hardware errors", 0xffe6dcc4, 1);
    for (unsigned i = 0; i < error_count && i < ERROR_ROWS; i++)
        d2_text(10, 205 + 9 * i, last_errors[(error_count - 1 - i) % ERROR_ROWS], 0xffa3a3ff, 1);
    d2_text(10, 257, "Up/Down  Threads    Cross  Continue    HOME  Exit", 0xffe6dcc4, 1);
    d2_flush();
    if (autotest_enabled()) {   /* autotest scripts keep counting frames (holds, shots, quit) on this page */
        sceGuFinish();
        sceGuSync(0, 0);
        autotest_tick();
        sceDisplayWaitVblankStart();
        g_draw_off = (unsigned)(uintptr_t)sceGuSwapBuffers();
        g_t_end = 0;
        g_frame++;
    } else present_unmeasured();
    if (refresh % 30 == 1) flush_log(0);
    return 1;
}

/* ---- debug automation (PPSSPP verification) ----
 * If "autotest.txt" exists next to the EBOOT, each line is one of
 *   shot N            save the frame drawn at frame N as shot_N.bmp (next to the EBOOT)
 *   hold MASK F0 F1   hold buttons MASK (plat.h BTN_* bits, decimal) from frame F0 to F1
 *   stick X Y F0 F1   hold the analog stick at X,Y (-1..1, +x right, +y down) from frame F0 to F1
 *   quit N            exit at frame N
 *   perf N            log profiler stats (core/prof.h) to log.txt every N frames (not counted in the log cap)
 * Absent file = no effect. */
#define MAX_AUTO 64
static int g_auto_n, g_auto_kind[MAX_AUTO], g_auto_a[MAX_AUTO], g_auto_b[MAX_AUTO], g_auto_c[MAX_AUTO];
static float g_auto_x[MAX_AUTO], g_auto_y[MAX_AUTO];

static void auto_load(void) {
    char path[sizeof(boot_dir) + 16];
    snprintf(path, sizeof(path), "%sautotest.txt", boot_dir);
    char *t = psp_load_bounded(path, NULL, 16384), *s;
    if (!t) return;
    for (s = t; s && *s && g_auto_n < MAX_AUTO; ) {
        int a = 0, b = 0, cc = 0;
        float fx = 0, fy = 0;
        if (sscanf(s, "stick %f %f %d %d", &fx, &fy, &b, &cc) == 4) {
            g_auto_kind[g_auto_n] = 4; g_auto_x[g_auto_n] = fx < -1 ? -1 : fx > 1 ? 1 : fx;
            g_auto_y[g_auto_n] = fy < -1 ? -1 : fy > 1 ? 1 : fy; g_auto_b[g_auto_n] = b; g_auto_c[g_auto_n++] = cc;
        } else if (sscanf(s, "shot %d", &a) == 1) { g_auto_kind[g_auto_n] = 1; g_auto_a[g_auto_n++] = a; }
        else if (sscanf(s, "hold %d %d %d", &a, &b, &cc) == 3) {
            g_auto_kind[g_auto_n] = 2; g_auto_a[g_auto_n] = a; g_auto_b[g_auto_n] = b; g_auto_c[g_auto_n++] = cc;
        } else if (sscanf(s, "quit %d", &a) == 1) { g_auto_kind[g_auto_n] = 3; g_auto_a[g_auto_n++] = a; }
        else if (sscanf(s, "perf %d", &a) == 1 && a > 0) g_perf_every = a;
        else if (!strncmp(s, "env ", 4)) {   /* env NAME=VALUE: diagnostics switches read by getenv (PN_AMB_AUDIT) */
            char kv[64], *eq;
            if (sscanf(s + 4, "%63s", kv) == 1 && (eq = strchr(kv, '=')) && eq > kv) { *eq = 0; setenv(kv, eq + 1, 1); }
        }
        s = strchr(s, '\n');
        if (s) s++;
    }
    free(t);
    plat_log("autotest: %d commands", g_auto_n);
}

static uint32_t auto_buttons(void) {
    uint32_t m = 0;
    int i;
    for (i = 0; i < g_auto_n; i++)
        if (g_auto_kind[i] == 2 && g_frame >= g_auto_b[i] && g_frame < g_auto_c[i]) m |= (uint32_t)g_auto_a[i];
    return m;
}

static int auto_stick(float *ax, float *ay) {
    int i;
    for (i = 0; i < g_auto_n; i++)
        if (g_auto_kind[i] == 4 && g_frame >= g_auto_b[i] && g_frame < g_auto_c[i]) {
            *ax = g_auto_x[i]; *ay = g_auto_y[i];
            return 1;
        }
    return 0;
}

enum { BMP_HEADER = 54, BMP_SIZE = BMP_HEADER + SCR_W * 3 * SCR_H };
static PspIoJob capture_job;
static unsigned char *capture_pixels;
static char capture_path[sizeof(boot_dir) + 32];
static int capture_result, capture_frame;

static void capture_write(void *arg) {
    SceUID fd = sceIoOpen(capture_path, PSP_O_WRONLY | PSP_O_CREAT | PSP_O_TRUNC, 0666);
    capture_result = fd;
    if (fd < 0) return;
    capture_result = write_bytes(fd, arg, BMP_SIZE);
    int closed = sceIoClose(fd);
    if (!capture_result) capture_result = closed;
}

static void collect_capture(int wait) {
    if (!capture_pixels || !psp_io_collect(&capture_job, wait)) return;
    if (capture_result < 0) psp_hw_error("capture write", capture_result);
    else plat_log("autotest: saved shot_%d.bmp", capture_frame);
    free(capture_pixels);
    capture_pixels = NULL;
}

static void save_bmp(int frame) {
    if (capture_pixels) { psp_hw_error("capture still writing", -1); return; }
    unsigned char *hdr = plat_alloc_aligned(BMP_SIZE);
    if (!hdr) { psp_hw_error("capture allocation", -1); return; }
    const uint32_t *fb = (const uint32_t *)((uintptr_t)sceGeEdramGetAddr() | 0x40000000u) + g_draw_off / 4;
    uint32_t size = BMP_SIZE, width = SCR_W, height = SCR_H;
    memset(hdr, 0, BMP_HEADER);
    hdr[0] = 'B'; hdr[1] = 'M';
    memcpy(hdr + 2, &size, 4);
    hdr[10] = BMP_HEADER; hdr[14] = 40;
    memcpy(hdr + 18, &width, 4);
    memcpy(hdr + 22, &height, 4);
    hdr[26] = 1; hdr[28] = 24;
    unsigned char *pixel = hdr + BMP_HEADER;
    for (int y = SCR_H - 1; y >= 0; y--) {
        for (int x = 0; x < SCR_W; x++) {
            uint32_t p = fb[y * BUF_W + x];
            *pixel++ = p >> 16;
            *pixel++ = p >> 8;
            *pixel++ = p;
        }
    }
    snprintf(capture_path, sizeof(capture_path), "%sshot_%d.bmp", boot_dir, frame);
    if (psp_io_submit(&capture_job, capture_write, hdr) != 0) {
        free(hdr);
        psp_hw_error("capture queue", -1);
        return;
    }
    capture_frame = frame;
    capture_pixels = hdr;
}

/* ---- frame ---- */
void plat_frame_begin(uint32_t c) {
    g_t_begin = plat_time();
    if (g_t_end > 0) prof_add_time(PROF_UPDATE, g_t_begin - g_t_end);
    sceGuStart(GU_DIRECT, g_list);
    sceGuClearColor(c | 0xff000000u);
    sceGuClearDepth(0);
    sceGuDepthMask(GU_FALSE);
    sceGuClear(GU_COLOR_BUFFER_BIT | GU_DEPTH_BUFFER_BIT);
}

static int autotest_enabled(void) { return g_auto_n > 0; }

/* Scripted shots and quit for the frame about to be presented. */
static void autotest_tick(void) {
    collect_capture(0);
    for (int i = 0; i < g_auto_n; i++) {
        if (g_auto_kind[i] == 1 && g_auto_a[i] == g_frame) save_bmp(g_frame);
        if (g_auto_kind[i] == 3 && g_auto_a[i] == g_frame) plat_request_quit();
    }
}

void plat_frame_end(void) {
    double t0, t1, t2;
    prof_hud_draw();
    t0 = plat_time();
    prof_add_time(PROF_DRAW, t0 - g_t_begin);
    int used = sceGuFinish();
    if (used > 0) {
        if ((unsigned)used > list_high) list_high = (unsigned)used;
        prof_set(PC_LIST_BYTES, used);
    }
    sceGuSync(0, 0);
    t1 = plat_time();
    prof_add_time(PROF_GPU, t1 - t0);
    autotest_tick();
    t2 = plat_time();
    sceDisplayWaitVblankStart();
    g_draw_off = (unsigned)(uintptr_t)sceGuSwapBuffers();
    g_frame++;
    {
        double now = plat_time();
        prof_add_time(PROF_VBLANK, now - t2);
        if (g_t_end > 0) {
            double elapsed = now - g_t_end;
            prof_add_time(PROF_FRAME, elapsed);
            frame_bands[elapsed < 0.025 ? 0 : elapsed < 0.041667 ? 1 : 2]++;
        }
        g_t_end = now;
    }
    prof_frame();
    if ((g_frame % 30) == 0) {
        heap_used();
        flush_log(0);
    }
    if (g_perf_every > 0 && g_frame % g_perf_every == 0) {
        char buf[512];
        int n = prof_window_line(buf, (int)sizeof(buf) - 2);
        if (n > (int)sizeof(buf) - 2) n = (int)sizeof(buf) - 2;
        buf[n++] = '\n';
        log_append(buf, n);
        plat_log("GE: verts/bytes 8B %u/%u 12B %u/%u 16B %u/%u 24B %u/%u, list peak %u B drops %u, frames 17/33/50+ ms %u/%u/%u",
                 submitted[0], submitted[0] * 8, submitted[1], submitted[1] * 12,
                 submitted[2], submitted[2] * 16, submitted[3], submitted[3] * 24,
                 list_high, dropped_draws, frame_bands[0], frame_bands[1], frame_bands[2]);
        memset(submitted, 0, sizeof(submitted));
        memset(frame_bands, 0, sizeof(frame_bands));
        dropped_draws = 0;
    }
}

/* ---- render ---- */
static int list_room(int bytes) { return sceGuCheckList() + bytes + LIST_RESERVE <= LIST_BYTES; }

static void load(int mode, const float *m) {
    ScePspFMatrix4 __attribute__((aligned(16))) t;
    sceGumMatrixMode(mode);
    if (m) {
        memcpy(&t, m, sizeof(t));
        sceGumLoadMatrix(&t);
    } else sceGumLoadIdentity();
}
void r_set_projection(const float m[16]) { load(GU_PROJECTION, m); }
void r_set_view(const float m[16]) { load(GU_VIEW, m); }
static int g_mesh_mat;               /* model matrix currently holds g_mesh_o/g_mesh_s */
static float g_mesh_o[3], g_mesh_s[3];
void r_set_model(const float *m) { g_mesh_mat = 0; load(GU_MODEL, m); }
void r_begin_2d(void) {
    static const float o[16] = {2.0f / SCR_W, 0, 0, 0, 0, -2.0f / SCR_H, 0, 0, 0, 0, -1, 0, -1, 1, 0, 1};
    load(GU_PROJECTION, o);
    load(GU_VIEW, NULL);
    r_set_model(NULL);
    r_depth(0);
    r_fog(0, 0, 0, 0);
    r_blend(1);
    r_cull(0);
}
void r_depth(int on) {
    if (!list_room(64)) return;
    if (on) { sceGuEnable(GU_DEPTH_TEST); sceGuDepthMask(GU_FALSE); }   /* mask FALSE = writes on */
    else { sceGuDisable(GU_DEPTH_TEST); sceGuDepthMask(GU_TRUE); }
}
void r_world_light(uint32_t abgr) {
    if (world_light == abgr || !list_room(64)) return;
    if (abgr == UINT32_MAX) sceGuDisable(GU_LIGHTING);
    else {
        sceGuAmbient(abgr);
        if (world_light == UINT32_MAX) sceGuEnable(GU_LIGHTING);
    }
    world_light = abgr;
}
void r_fog(int on, float start, float end, uint32_t c) {
    if (!list_room(64)) return;
    if (on) { sceGuFog(start, end, c); sceGuEnable(GU_FOG); }
    else sceGuDisable(GU_FOG);
}
void r_blend(int on) {
    if (!list_room(64)) return;
    if (on) sceGuEnable(GU_BLEND);
    else sceGuDisable(GU_BLEND);
}
void r_blend_add(int on) {
    if (!list_room(64)) return;
    if (on) {
        sceGuEnable(GU_BLEND);
        sceGuBlendFunc(GU_ADD, GU_SRC_ALPHA, GU_FIX, 0, 0xffffffff);
        sceGuDepthMask(GU_TRUE);       /* TRUE = writes off */
    } else {
        sceGuBlendFunc(GU_ADD, GU_SRC_ALPHA, GU_ONE_MINUS_SRC_ALPHA, 0, 0);
        sceGuDepthMask(GU_FALSE);
        sceGuDisable(GU_BLEND);
    }
}
void r_depth_write(int on) {
    if (!list_room(16)) return;
    sceGuDepthMask(on ? GU_FALSE : GU_TRUE);   /* TRUE = writes off */
}
void r_cull(int on) {
    if (!list_room(64)) return;
    if (on) sceGuEnable(GU_CULL_FACE);
    else sceGuDisable(GU_CULL_FACE);
}

static int draw(int prim, int fmt, const void *v, int stride, int n, int flags, int step) {
    const char *p = v;
    int max = R_DRAW_MAX_VERTICES - (R_DRAW_MAX_VERTICES % step);
    int drawn = 0;
    while (n >= step) {
        int k = n > max ? max : n;
        const void *src = p;
        k -= k % step;
        int bytes = (flags & R_PERSIST) ? 0 : k * stride;
        if (!psp_account_draw(list_room(bytes + DRAW_COMMAND_BYTES), k, stride, submitted, &dropped_draws)) break;
        if (!(flags & R_PERSIST)) {
            /* sceGuGetMemory returns the uncached alias from sceGuStart. */
            void *copy = sceGuGetMemory(bytes);
            memcpy(copy, p, bytes);
            src = copy;
        }
        sceGumDrawArray(prim, fmt | GU_TRANSFORM_3D, k, 0, src);
        drawn += k;
        p += k * stride;
        n -= k;
    }
    return drawn;
}

void r_draw_tris(const Vertex *v, int n, int flags) {
    draw(GU_TRIANGLES, GU_COLOR_8888 | GU_VERTEX_32BITF, v, sizeof(Vertex), n, flags, 3);
}
void r_draw_lines(const Vertex *v, int n, int flags) {
    draw(GU_LINES, GU_COLOR_8888 | GU_VERTEX_32BITF, v, sizeof(Vertex), n, flags, 2);
}

int r_mesh_format(void) { return MESH_S16; }
static void mesh_model(const float o[3], const float s[3]) {
    if (!g_mesh_mat || memcmp(o, g_mesh_o, sizeof(g_mesh_o)) || memcmp(s, g_mesh_s, sizeof(g_mesh_s))) {
        float m[16];
        mesh_matrix(m, o, s);
        load(GU_MODEL, m);
        memcpy(g_mesh_o, o, sizeof(g_mesh_o));
        memcpy(g_mesh_s, s, sizeof(g_mesh_s));
        g_mesh_mat = 1;
    }
}
void r_draw_mesh(const void *v, int n, int fmt, const float o[3], const float s[3]) {
    if (fmt != MESH_S16) { r_draw_tris(v, n, R_PERSIST); return; }
    mesh_model(o, s);
    draw(GU_TRIANGLES, GU_COLOR_5650 | GU_VERTEX_16BIT, v, sizeof(MeshV16), n, R_PERSIST, 3);
}

void r_draw_mesh_morph(const void *pairs, int n, int fmt, const float o[3], const float s[3], float t) {
    if (fmt != MESH_S16 || !list_room(64)) return;
    mesh_model(o, s);
    sceGuMorphWeight(0, 1.0f - t);
    sceGuMorphWeight(1, t);
    draw(GU_TRIANGLES, GU_COLOR_5650 | GU_VERTEX_16BIT | GU_VERTICES(2), pairs, 2 * sizeof(MeshV16), n, R_PERSIST, 3);
}

uint64_t r_materials_upload(const PntxSet *set) {
    unsigned used = TGT_OFF + TGT_SIZE, capacity = sceGeEdramGetSize();
    unsigned id, vram = 0, ram = 0;
    uint8_t *edram = (uint8_t *)sceGeEdramGetAddr();
    uint64_t available = 0;
    if (set != &g_material_source) g_material_source = *set;
    g_materials = *set;
    for (id = 1; id <= PN_MATERIALS; id++) {
        PntxMaterial *m = &g_materials.material[id];
        unsigned l, bytes = 0;
        if (!m->levels) continue;
        available |= UINT64_C(1) << (id - 1);
        plat_cache_flush(m->palette, 4u << m->bits);
        for (l = 0; l < m->levels; l++) bytes += m->mip[l].bytes;
        if (edram && used <= capacity && bytes <= capacity - used) {
            uint8_t *dst = edram + used;
            memcpy(dst, m->mip[0].pixels, bytes);
            plat_cache_flush(dst, bytes);
            for (l = 0; l < m->levels; l++) {
                m->mip[l].pixels = dst;
                dst += m->mip[l].bytes;
            }
            used += bytes;
            vram += bytes;
            if (verbose_hw) plat_log("VRAM: material %u at %06x (%u B)", id, used - bytes, bytes);
        } else {
            if (verbose_hw) plat_log("VRAM: material %u in RAM (%u B)", id, bytes);
            plat_cache_flush(m->mip[0].pixels, bytes);
            ram += bytes;
        }
    }
    g_vram_used = used;
    plat_log("gfx: material texels %u bytes VRAM, %u bytes RAM", vram, ram);
    return available;
}

void r_material_bind(unsigned id) {
    if (!list_room(DRAW_COMMAND_BYTES)) return;
    const PntxMaterial *m;
    unsigned l;
    if (!id) {
        sceGuDisable(GU_TEXTURE_2D);
        g_material_active = 0;
        return;
    }
    m = &g_materials.material[id];
    if (!g_material_active) sceGuEnable(GU_TEXTURE_2D);
    g_material_active = 1;
    g_uv_scaled = -1;
    sceGuTexMode(m->bits == 4 ? GU_PSM_T4 : GU_PSM_T8, m->levels - 1, 0, GU_TRUE);
    sceGuClutMode(GU_PSM_8888, 0, (1 << m->bits) - 1, 0);
    sceGuClutLoad((1 << m->bits) / 8, m->palette);
    for (l = 0; l < m->levels; l++) {
        const PntxLevel *v = &m->mip[l];
        sceGuTexImage(l, v->width, v->height, v->stride, v->pixels);
    }
    sceGuTexFunc(GU_TFX_MODULATE, GU_TCC_RGB);
    sceGuTexWrap(GU_REPEAT, GU_REPEAT);
    sceGuTexMapMode(GU_TEXTURE_COORDS, 0, 0);
    sceGuTexOffset(0.0f, 0.0f);
    sceGuTexLevelMode(GU_TEXTURE_AUTO, 0.0f);
    sceGuTexFilter(m->levels > 1 ? GU_LINEAR_MIPMAP_NEAREST : GU_LINEAR, GU_LINEAR);
}

static void material_uv_scale(int compact) {
    if (g_material_active && g_uv_scaled != compact && list_room(64)) {
        float scale = compact ? 32768.0f / MESH_UV_STEPS : 1.0f;
        sceGuTexScale(scale, scale);
        g_uv_scaled = compact;
    }
}

static int material_vtype(int fmt) {
    int flags = fmt == MESH_T16 ? GU_TEXTURE_16BIT : GU_TEXTURE_32BITF;
    return flags | (fmt == MESH_TF32 ? GU_COLOR_8888 | GU_VERTEX_32BITF : GU_COLOR_5650 | GU_VERTEX_16BIT);
}

static void material_mesh_state(int fmt, const float o[3], const float s[3]) {
    if (fmt != MESH_TF32) mesh_model(o, s);
    material_uv_scale(fmt == MESH_T16);
}

int r_draw_material_mesh(const void *v, int n, int fmt, const float o[3], const float s[3]) {
    material_mesh_state(fmt, o, s);
    return draw(GU_TRIANGLES, material_vtype(fmt), v, mesh_tvsize(fmt), n, R_PERSIST, 3);
}

void r_build_material_call(void *list, const void *v, int n, int fmt) {
    uint32_t *cmd = list;
    uintptr_t addr = (uintptr_t)v;
    /* The same GE words as sceGuDrawArray + sceGuFinish in GU_CALL_NORMAL.
     * GU's list context belongs to the render thread, so only emit into this private buffer. */
    cmd[0] = 0x12000000u | (material_vtype(fmt) | GU_TRANSFORM_3D); /* VTYPE */
    cmd[1] = 0x10000000u | ((addr >> 8) & 0x000f0000u);           /* BASE */
    cmd[2] = 0x01000000u | (addr & 0x00ffffffu);                    /* VADDR */
    cmd[3] = 0x04000000u | (GU_TRIANGLES << 16) | n;                /* PRIM */
    cmd[4] = 0x0b000000u;                                          /* RET */
    cmd[5] = cmd[6] = cmd[7] = 0;
}

int r_draw_material_call(const void *list, int n, int stride, int fmt, const float o[3], const float s[3]) {
    /* Same accounting as draw(): a full list drops the span (counted), nothing is emitted. */
    if (!psp_account_draw(list_room(DRAW_COMMAND_BYTES), n, stride, submitted, &dropped_draws)) return 0;
    material_mesh_state(fmt, o, s);
    sceGumUpdateMatrix();
    sceGuCallList(list);
    return n;
}

int r_draw_material_tris(const TVertex *v, int n) {
    material_uv_scale(0);
    return draw(GU_TRIANGLES, GU_TEXTURE_32BITF | GU_COLOR_8888 | GU_VERTEX_32BITF, v, sizeof(TVertex), n, 0, 3);
}
void r_font_texture(const uint32_t *rgba) {
    memcpy(g_font, rgba, sizeof(g_font));
    sceKernelDcacheWritebackRange(g_font, sizeof(g_font));
    g_font_ok = 1;
}

void r_draw_text_tris(const TVertex *v, int n) {
    if (!g_font_ok || n < 3) return;
    if (!list_room(256)) { dropped_draws++; return; }
    sceGuEnable(GU_TEXTURE_2D);
    sceGuTexMode(GU_PSM_8888, 0, 0, 0);
    sceGuTexImage(0, 128, 64, 128, g_font);
    sceGuTexFunc(GU_TFX_MODULATE, GU_TCC_RGBA);
    sceGuTexFilter(GU_NEAREST, GU_NEAREST);
    sceGuTexWrap(GU_CLAMP, GU_CLAMP);
    sceGuTexScale(1.0f, 1.0f);
    sceGuTexOffset(0.0f, 0.0f);
    sceGuTexFlush();
    draw(GU_TRIANGLES, GU_TEXTURE_32BITF | GU_COLOR_8888 | GU_VERTEX_32BITF, v, sizeof(TVertex), n, 0, 3);
    sceGuDisable(GU_TEXTURE_2D);
}

/* ---- offscreen render target (minimap) ---- */
int r_target_begin(void) {
    static const float o[16] = {2.0f / R_TARGET_SIZE, 0, 0, 0, 0, -2.0f / R_TARGET_SIZE, 0, 0, 0, 0, -1, 0, -1, 1, 0, 1};
    if (!list_room(1024)) return 0;
    sceGuDrawBufferList(GU_PSM_8888, (void *)TGT_OFF, R_TARGET_SIZE);
    sceGuOffset(2048 - (R_TARGET_SIZE / 2), 2048 - (R_TARGET_SIZE / 2));
    sceGuViewport(2048, 2048, R_TARGET_SIZE, R_TARGET_SIZE);
    sceGuScissor(0, 0, R_TARGET_SIZE, R_TARGET_SIZE);
    load(GU_PROJECTION, o);
    load(GU_VIEW, NULL);
    r_set_model(NULL);
    r_depth(0);
    r_fog(0, 0, 0, 0);
    r_blend(0);
    r_cull(0);
    sceGuDisable(GU_TEXTURE_2D);
    g_material_active = 0;
    return 1;
}

void r_target_end(void) {
    sceGuDrawBufferList(GU_PSM_8888, (void *)g_draw_off, BUF_W);
    sceGuOffset(2048 - (SCR_W / 2), 2048 - (SCR_H / 2));
    sceGuViewport(2048, 2048, SCR_W, SCR_H);
    sceGuScissor(0, 0, SCR_W, SCR_H);
    sceGuTexFlush();   /* the texture cache may hold the target's previous contents */
}

void r_draw_target_tris(const TVertex *v, int n) {
    if (n < 3) return;
    if (!list_room(256)) { dropped_draws++; return; }
    sceGuEnable(GU_TEXTURE_2D);
    sceGuTexMode(GU_PSM_8888, 0, 0, 0);
    sceGuTexImage(0, R_TARGET_SIZE, R_TARGET_SIZE, R_TARGET_SIZE, (uint8_t *)sceGeEdramGetAddr() + TGT_OFF);
    sceGuTexFunc(GU_TFX_MODULATE, GU_TCC_RGB);
    sceGuTexFilter(GU_LINEAR, GU_LINEAR);
    sceGuTexWrap(GU_CLAMP, GU_CLAMP);
    sceGuTexScale(1.0f, 1.0f);
    sceGuTexOffset(0.0f, 0.0f);
    sceGuTexFlush();
    g_uv_scaled = -1;
    draw(GU_TRIANGLES, GU_TEXTURE_32BITF | GU_COLOR_8888 | GU_VERTEX_32BITF, v, sizeof(TVertex), n, 0, 3);
    sceGuDisable(GU_TEXTURE_2D);
    g_material_active = 0;
}
