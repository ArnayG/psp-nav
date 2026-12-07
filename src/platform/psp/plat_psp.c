/* PSP backend: sceGu/sceGum rendering, sceCtrl input, sceIo files.
 *
 * VRAM layout (2 MB): two 480x272 8888 framebuffers with stride 512 (2 x 544 KB) + one 16-bit depth
 * buffer (272 KB) + the 128x128 8888 minimap render target (64 KB) = 1424 KiB. World material textures
 * use the remaining eDRAM (624 KiB) when they fit. */
#include "../plat.h"
#include "../../core/prof.h"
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
#include <psprtc.h>
#include <pspiofilemgr.h>
#include <malloc.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

PSP_MODULE_INFO("PSP Nav", PSP_MODULE_USER, 1, 0);
PSP_MAIN_THREAD_ATTR(THREAD_ATTR_USER | THREAD_ATTR_VFPU);
PSP_HEAP_SIZE_KB(-1024);

#define BUF_W 512
#define FB_SIZE (BUF_W * SCR_H * 4)
#define ZB_SIZE (BUF_W * SCR_H * 2)
#define TGT_OFF (2 * FB_SIZE + ZB_SIZE)                 /* minimap render target (r_target_begin) */
#define TGT_SIZE (R_TARGET_SIZE * R_TARGET_SIZE * 4)
#define LIST_BYTES (1536 * 1024)
#define LIST_RESERVE (96 * 1024)   /* headroom for GE commands that sceGuGetMemory doesn't see */

static unsigned int __attribute__((aligned(64))) g_list[LIST_BYTES / 4];
static uint32_t __attribute__((aligned(16))) g_font[128 * 64];
static int g_font_ok, g_running = 1, g_frame, g_list_used;
static PntxSet g_materials;
static int g_material_active, g_uv_scaled;
static uint32_t g_prev_held;
static void auto_load(void);
static uint32_t auto_buttons(void);
static double g_t_begin, g_t_end;   /* profiler: last plat_frame_begin / plat_frame_end return */
static int g_perf_every;            /* autotest 'perf N': log profiler stats every N frames */

/* ---- HOME button exit callback ---- */
static int exit_cb(int a, int b, void *c) {
    (void)a; (void)b; (void)c;
    g_running = 0;
    return 0;
}
static int cb_thread(SceSize args, void *argp) {
    int cbid;
    (void)args; (void)argp;
    cbid = sceKernelCreateCallback("Exit Callback", exit_cb, NULL);
    sceKernelRegisterExitCallback(cbid);
    sceKernelSleepThreadCB();
    return 0;
}

/* Log to stdout and to log.txt next to the EBOOT (cwd = EBOOT dir), first 300 lines per run only. */
static int g_log_lines;
static void log_append(const char *buf, int n) {
    SceUID fd = sceIoOpen("log.txt", PSP_O_WRONLY | PSP_O_CREAT | (g_log_lines == 1 ? PSP_O_TRUNC : PSP_O_APPEND), 0777);
    if (fd >= 0) { sceIoWrite(fd, buf, n); sceIoClose(fd); }
}
void plat_log(const char *fmt, ...) {
    char buf[256];
    va_list ap;
    int n;
    va_start(ap, fmt);
    n = vsnprintf(buf, sizeof(buf) - 1, fmt, ap);
    va_end(ap);
    if (n < 0) return;
    if (n > (int)sizeof(buf) - 2) n = sizeof(buf) - 2;
    buf[n++] = '\n';
    buf[n] = 0;
    fputs(buf, stdout);
    if (g_log_lines++ < 300) log_append(buf, n);
}

const char *plat_name(void) { return "psp"; }

int plat_init(const PlatOpts *o) {
    int th;
    (void)o;
    th = sceKernelCreateThread("pn_cb", cb_thread, 0x11, 0xFA0, 0, 0);
    if (th >= 0) sceKernelStartThread(th, 0, 0);

    sceCtrlSetSamplingCycle(0);
    sceCtrlSetSamplingMode(PSP_CTRL_MODE_ANALOG);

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
    sceGumMatrixMode(GU_MODEL); sceGumLoadIdentity();
    auto_load();
    return 0;
}

void plat_shutdown(void) {
    sceGuTerm();
    sceKernelExitGame();
}

int plat_running(void) { return g_running; }
void plat_request_quit(void) { g_running = 0; }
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
void *plat_alloc_aligned(size_t size) { return memalign(16, size ? size : 16); }
void plat_free_aligned(void *p) { free(p); }
void plat_cache_flush(const void *p, size_t size) {
    if (p && size) sceKernelDcacheWritebackRange(p, (unsigned int)size);
}

void *plat_load_file(const char *path, size_t *size_out) {
    SceUID fd = sceIoOpen(path, PSP_O_RDONLY, 0);
    SceOff n;
    char *buf;
    if (fd < 0) return NULL;
    n = sceIoLseek(fd, 0, PSP_SEEK_END);
    sceIoLseek(fd, 0, PSP_SEEK_SET);
    if (n < 0 || n > 48 * 1024 * 1024) { sceIoClose(fd); return NULL; }
    buf = plat_alloc_aligned((size_t)n + 1);
    if (!buf) { sceIoClose(fd); return NULL; }
    if (n > 0 && sceIoRead(fd, buf, (SceSize)n) != (int)n) { sceIoClose(fd); free(buf); return NULL; }
    buf[n] = 0;
    sceIoClose(fd);
    if (size_out) *size_out = (size_t)n;
    return buf;
}

int plat_mkdir(const char *path) {
    SceUID d = sceIoDopen(path);
    if (d >= 0) { sceIoDclose(d); return 0; }
    return sceIoMkdir(path, 0777) < 0 ? -1 : 0;
}

int plat_write_file(const char *path, const void *data, size_t size) {
    SceUID fd = sceIoOpen(path, PSP_O_WRONLY | PSP_O_CREAT | PSP_O_TRUNC, 0777);
    int w;
    if (fd < 0) return -1;
    w = sceIoWrite(fd, data, (SceSize)size);
    sceIoClose(fd);
    return w == (int)size ? 0 : -1;
}

struct PlatFile { SceUID fd; int pending; };
PlatFile *plat_fopen(const char *path) {
    SceUID fd = sceIoOpen(path, PSP_O_RDONLY, 0);
    PlatFile *f;
    if (fd < 0) return NULL;
    f = malloc(sizeof(*f));
    if (!f) { sceIoClose(fd); return NULL; }
    f->fd = fd;
    f->pending = 0;
    return f;
}
int plat_fread_poll(PlatFile *f, int wait) {
    SceInt64 res = 0;
    int r;
    if (!f || !f->pending) return -1;
    r = wait ? sceIoWaitAsync(f->fd, &res) : sceIoPollAsync(f->fd, &res);
    if (r == 1) return -2;          /* poll: still reading */
    f->pending = 0;
    return r < 0 || res < 0 ? -1 : (int)res;
}
/* Memory Stick reads run at a few MB/s: a 130 KB chunk is tens of ms. The kernel's async IO keeps the
 * main thread drawing meanwhile. */
int plat_fread_async(PlatFile *f, uint32_t offset, void *dst, uint32_t size) {
    if (!f) return -1;
    if (f->pending) plat_fread_poll(f, 1);
    if (sceIoLseek(f->fd, (SceOff)offset, PSP_SEEK_SET) != (SceOff)offset) return -1;
    if (sceIoReadAsync(f->fd, dst, size) < 0) return -1;
    f->pending = 1;
    return 0;
}
int plat_fread_at(PlatFile *f, uint32_t offset, void *dst, uint32_t size) {
    if (f && f->pending) plat_fread_poll(f, 1);
    if (!f || sceIoLseek(f->fd, (SceOff)offset, PSP_SEEK_SET) != (SceOff)offset) return -1;
    return sceIoRead(f->fd, dst, size);
}
void plat_fclose(PlatFile *f) {
    if (!f) return;
    if (f->pending) plat_fread_poll(f, 1);
    sceIoClose(f->fd);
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
static unsigned g_draw_off;   /* VRAM offset of the buffer being drawn */

static void auto_load(void) {
    char *t = plat_load_file("autotest.txt", NULL), *s;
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

static void save_bmp(int frame) {
    static unsigned char row[SCR_W * 3];
    unsigned char hdr[54];
    const uint32_t *fb = (const uint32_t *)(0x44000000u + g_draw_off);   /* uncached VRAM */
    char name[32];
    unsigned size = 54 + SCR_W * 3 * SCR_H;
    SceUID fd;
    int y, x;
    snprintf(name, sizeof(name), "shot_%d.bmp", frame);
    fd = sceIoOpen(name, PSP_O_WRONLY | PSP_O_CREAT | PSP_O_TRUNC, 0777);
    if (fd < 0) return;
    memset(hdr, 0, sizeof(hdr));
    hdr[0] = 'B'; hdr[1] = 'M';
    memcpy(hdr + 2, &size, 4);
    hdr[10] = 54; hdr[14] = 40;
    { int w = SCR_W, h = SCR_H; memcpy(hdr + 18, &w, 4); memcpy(hdr + 22, &h, 4); }
    hdr[26] = 1; hdr[28] = 24;
    sceIoWrite(fd, hdr, 54);
    for (y = SCR_H - 1; y >= 0; y--) {
        for (x = 0; x < SCR_W; x++) {
            uint32_t p = fb[y * BUF_W + x];
            row[x * 3] = (p >> 16) & 0xff; row[x * 3 + 1] = (p >> 8) & 0xff; row[x * 3 + 2] = p & 0xff;
        }
        sceIoWrite(fd, row, sizeof(row));
    }
    sceIoClose(fd);
    plat_log("autotest: saved %s", name);
}

/* ---- frame ---- */
void plat_frame_begin(uint32_t c) {
    g_t_begin = plat_time();
    if (g_t_end > 0) prof_add_time(PROF_UPDATE, g_t_begin - g_t_end);
    sceGuStart(GU_DIRECT, g_list);
    g_list_used = 0;
    sceGuClearColor(c | 0xff000000u);
    sceGuClearDepth(0);
    sceGuDepthMask(GU_FALSE);
    sceGuClear(GU_COLOR_BUFFER_BIT | GU_DEPTH_BUFFER_BIT);
}

void plat_frame_end(void) {
    int i;
    double t0, t1, t2;
    prof_hud_draw();
    prof_set(PC_LIST_BYTES, sceGuCheckList());
    t0 = plat_time();
    prof_add_time(PROF_DRAW, t0 - g_t_begin);
    sceGuFinish();
    sceGuSync(0, 0);
    t1 = plat_time();
    prof_add_time(PROF_GPU, t1 - t0);
    for (i = 0; i < g_auto_n; i++) {
        if (g_auto_kind[i] == 1 && g_auto_a[i] == g_frame) save_bmp(g_frame);
        if (g_auto_kind[i] == 3 && g_auto_a[i] == g_frame) g_running = 0;
    }
    t2 = plat_time();
    sceDisplayWaitVblankStart();
    g_draw_off = (unsigned)(uintptr_t)sceGuSwapBuffers();
    g_frame++;
    {
        double now = plat_time();
        prof_add_time(PROF_VBLANK, now - t2);
        if (g_t_end > 0) prof_add_time(PROF_FRAME, now - g_t_end);
        g_t_end = now;
    }
    prof_frame();
    if (g_perf_every > 0 && g_frame % g_perf_every == 0) {
        char buf[512];
        int n = prof_window_line(buf, (int)sizeof(buf) - 2);
        if (n > (int)sizeof(buf) - 2) n = (int)sizeof(buf) - 2;
        buf[n++] = '\n';
        log_append(buf, n);
    }
}

/* ---- render ---- */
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
    if (on) { sceGuEnable(GU_DEPTH_TEST); sceGuDepthMask(GU_FALSE); }   /* mask FALSE = writes on */
    else { sceGuDisable(GU_DEPTH_TEST); sceGuDepthMask(GU_TRUE); }
}
void r_world_light(uint32_t abgr) {
    static uint32_t current = UINT32_MAX;
    if (current == abgr) return;
    if (abgr == UINT32_MAX) sceGuDisable(GU_LIGHTING);
    else {
        sceGuAmbient(abgr);
        if (current == UINT32_MAX) sceGuEnable(GU_LIGHTING);
    }
    current = abgr;
}
void r_fog(int on, float start, float end, uint32_t c) {
    if (on) { sceGuFog(start, end, c); sceGuEnable(GU_FOG); }
    else sceGuDisable(GU_FOG);
}
void r_blend(int on) { if (on) sceGuEnable(GU_BLEND); else sceGuDisable(GU_BLEND); }
void r_blend_add(int on) {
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
void r_cull(int on) { if (on) sceGuEnable(GU_CULL_FACE); else sceGuDisable(GU_CULL_FACE); }

/* Copy transient vertices into display-list memory (valid until the GE has consumed the list). */
/* Real bytes used in the display list (every GE command and sceGuGetMemory block, matrices included).
 * Anything that would push it past LIST_BYTES - LIST_RESERVE is dropped instead of overrunning g_list. */
static int list_room(int bytes) { return sceGuCheckList() + bytes + LIST_RESERVE <= LIST_BYTES; }

static void *list_copy(const void *src, int bytes) {
    void *dst;
    if (!list_room(bytes + 64)) return NULL;   /* would overflow: drop */
    dst = sceGuGetMemory(bytes);
    g_list_used += bytes + 16;
    memcpy(dst, src, bytes);
    sceKernelDcacheWritebackRange(dst, bytes);
    return dst;
}

static void draw(int prim, int fmt, const void *v, int stride, int n, int flags, int step) {
    const char *p = v;
    int max = R_DRAW_MAX_VERTICES - (R_DRAW_MAX_VERTICES % step);
    while (n >= step) {
        int k = n > max ? max : n;
        const void *src = p;
        k -= k % step;
        if (!list_room(256)) return;            /* draw command + a possible matrix upload */
        if (!(flags & R_PERSIST)) {
            src = list_copy(p, k * stride);
            if (!src) return;
        }
        sceGumDrawArray(prim, fmt | GU_TRANSFORM_3D, k, 0, src);
        g_list_used += 64;
        p += k * stride;
        n -= k;
    }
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

uint64_t r_materials_upload(const PntxSet *set) {
    unsigned used = TGT_OFF + TGT_SIZE, capacity = sceGeEdramGetSize();
    unsigned id, vram = 0, ram = 0;
    uint8_t *edram = (uint8_t *)sceGeEdramGetAddr();
    uint64_t available = 0;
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
        } else {
            plat_cache_flush(m->mip[0].pixels, bytes);
            ram += bytes;
        }
    }
    plat_log("gfx: material texels %u bytes VRAM, %u bytes RAM", vram, ram);
    return available;
}

void r_material_bind(unsigned id) {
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
    if (g_material_active && g_uv_scaled != compact) {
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

void r_draw_material_mesh(const void *v, int n, int fmt, const float o[3], const float s[3]) {
    material_mesh_state(fmt, o, s);
    draw(GU_TRIANGLES, material_vtype(fmt), v, mesh_tvsize(fmt), n, R_PERSIST, 3);
}

void r_build_material_call(void *list, const void *v, int n, int fmt) {
    static uint32_t __attribute__((aligned(64))) scratch[R_MATERIAL_CALL_BYTES / 4];
    const void *uncached = (const void *)((uintptr_t)scratch | 0x40000000u);
    int bytes;
    /* GU writes through the uncached alias. Copy into the chunk's cached
     * allocation and flush it with the rest of the chunk. */
    sceGuStart(GU_CALL, scratch);
    sceGuDrawArray(GU_TRIANGLES, material_vtype(fmt) | GU_TRANSFORM_3D, n, NULL, v);
    bytes = sceGuFinish();
    memcpy(list, uncached, bytes);
}

void r_draw_material_call(const void *list, int fmt, const float o[3], const float s[3]) {
    if (!list_room(256)) return;
    material_mesh_state(fmt, o, s);
    sceGumUpdateMatrix();
    sceGuCallList(list);
}

void r_draw_material_tris(const TVertex *v, int n) {
    material_uv_scale(0);
    draw(GU_TRIANGLES, GU_TEXTURE_32BITF | GU_COLOR_8888 | GU_VERTEX_32BITF, v, sizeof(TVertex), n, 0, 3);
}
void r_font_texture(const uint32_t *rgba) {
    memcpy(g_font, rgba, sizeof(g_font));
    sceKernelDcacheWritebackRange(g_font, sizeof(g_font));
    g_font_ok = 1;
}

void r_draw_text_tris(const TVertex *v, int n) {
    if (!g_font_ok || n < 3) return;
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
