#include "../loader.h"
/* Desktop backend: SDL2 window + legacy OpenGL 2.1 fixed function.
 * Renders into an offscreen FBO of 480*scale x 272*scale, then blits it to the window. Screenshots
 * read the FBO, so they work with a hidden window too. */
#include "../plat.h"
#include "../../core/prof.h"
#include "../../data/textures.h"
#include "../../world3d/mesh.h"
#include "file_atomic.h"
#include <SDL.h>
#define GL_GLEXT_PROTOTYPES
#include <SDL_opengl.h>
#include <stdarg.h>
#include <time.h>
#include <sys/stat.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static SDL_Window *g_win;
static SDL_GLContext g_ctx;
static SDL_GameController *g_pad;
static int g_scale = 2, g_running = 1, g_frame, g_max_frames;
static const char *g_shot;
static GLuint g_fbo, g_fbo_color, g_fbo_depth, g_font_tex;
static GLuint g_material_tex[PN_MATERIALS + 1];
static uint32_t g_inject, g_prev_held;
static float g_proj[16], g_view[16], g_model[16];
static int g_have_model;
static double g_t_begin, g_t_end;   /* profiler: last plat_frame_begin / plat_frame_end return */
static int g_perf_every;            /* env PN_PERF=N: log profiler stats to stderr every N frames */

void plat_log(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vfprintf(stderr, fmt, ap);
    va_end(ap);
    fputc('\n', stderr);
}

const char *plat_name(void) { return "desktop"; }

int plat_init(const PlatOpts *o) {
    int w, h;
    Uint32 flags = SDL_WINDOW_OPENGL;
    g_max_frames = o ? o->frames : 0;
    if (getenv("PN_PERF")) g_perf_every = atoi(getenv("PN_PERF"));
    g_shot = o ? o->screenshot : NULL;
    if (o && o->scale > 0) g_scale = o->scale;
    /* Hidden, headless and agent runs must never take keyboard focus from the user's apps (macOS: no
     * activation, no Dock icon). PN_BACKGROUND=1 asks for the same on a visible window. */
    if ((o && (o->hidden || o->headless)) || (getenv("PN_BACKGROUND") && !strcmp(getenv("PN_BACKGROUND"), "1")))
        SDL_SetHint(SDL_HINT_MAC_BACKGROUND_APP, "1");
    if (o && o->headless) {
        if (g_max_frames <= 0 || g_shot) {
            plat_log("--headless requires --frames and cannot capture a screenshot");
            return -1;
        }
        if (SDL_Init(SDL_INIT_EVENTS | SDL_INIT_TIMER) != 0) {
            plat_log("SDL_Init: %s", SDL_GetError());
            return -1;
        }
#ifdef PN_DESKTOP_LOADER
        loader_start();
#endif
        plat_log("desktop: headless");
        return 0;
    }
    if (SDL_Init(SDL_INIT_VIDEO | SDL_INIT_GAMECONTROLLER | SDL_INIT_TIMER) != 0) {
        plat_log("SDL_Init: %s", SDL_GetError());
        return -1;
    }
    SDL_GL_SetAttribute(SDL_GL_CONTEXT_MAJOR_VERSION, 2);
    SDL_GL_SetAttribute(SDL_GL_CONTEXT_MINOR_VERSION, 1);
    SDL_GL_SetAttribute(SDL_GL_DOUBLEBUFFER, 1);
    SDL_GL_SetAttribute(SDL_GL_DEPTH_SIZE, 24);
    if (o && o->hidden) flags |= SDL_WINDOW_HIDDEN;
    w = SCR_W * g_scale; h = SCR_H * g_scale;
    g_win = SDL_CreateWindow("PSP Nav", SDL_WINDOWPOS_CENTERED, SDL_WINDOWPOS_CENTERED, w, h, flags);
    if (!g_win) { plat_log("SDL_CreateWindow: %s", SDL_GetError()); return -1; }
    g_ctx = SDL_GL_CreateContext(g_win);
    if (!g_ctx) { plat_log("GL context: %s", SDL_GetError()); return -1; }
    SDL_GL_SetSwapInterval(g_max_frames > 0 ? 0 : 1);

    glGenFramebuffersEXT(1, &g_fbo);
    glBindFramebufferEXT(GL_FRAMEBUFFER_EXT, g_fbo);
    glGenRenderbuffersEXT(1, &g_fbo_color);
    glBindRenderbufferEXT(GL_RENDERBUFFER_EXT, g_fbo_color);
    glRenderbufferStorageEXT(GL_RENDERBUFFER_EXT, GL_RGBA8, w, h);
    glFramebufferRenderbufferEXT(GL_FRAMEBUFFER_EXT, GL_COLOR_ATTACHMENT0_EXT, GL_RENDERBUFFER_EXT, g_fbo_color);
    glGenRenderbuffersEXT(1, &g_fbo_depth);
    glBindRenderbufferEXT(GL_RENDERBUFFER_EXT, g_fbo_depth);
    glRenderbufferStorageEXT(GL_RENDERBUFFER_EXT, GL_DEPTH_COMPONENT24, w, h);
    glFramebufferRenderbufferEXT(GL_FRAMEBUFFER_EXT, GL_DEPTH_ATTACHMENT_EXT, GL_RENDERBUFFER_EXT, g_fbo_depth);
    if (glCheckFramebufferStatusEXT(GL_FRAMEBUFFER_EXT) != GL_FRAMEBUFFER_COMPLETE_EXT) {
        plat_log("FBO incomplete");
        return -1;
    }
    glLineWidth((float)g_scale);
    glDisable(GL_LIGHTING);
    glShadeModel(GL_SMOOTH);
    glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA);
    glFogi(GL_FOG_MODE, GL_LINEAR);
    glHint(GL_FOG_HINT, GL_NICEST);
    glDepthFunc(GL_LEQUAL);
    glCullFace(GL_BACK);
    glFrontFace(GL_CCW);
    {
        int i;
        for (i = 0; i < 16; i++) g_proj[i] = g_view[i] = g_model[i] = (i % 5 == 0) ? 1.0f : 0.0f;
    }
    {
        int i;
        for (i = 0; i < SDL_NumJoysticks(); i++)
            if (SDL_IsGameController(i)) { g_pad = SDL_GameControllerOpen(i); break; }
    }
#ifdef PN_DESKTOP_LOADER
    loader_start();
#endif
    plat_log("desktop: window %dx%d (scale %d)%s", w, h, g_scale, g_pad ? ", controller found" : "");
    return 0;
}

void plat_shutdown(void) {
#ifdef PN_DESKTOP_LOADER
    loader_stop();
#endif
    if (g_pad) SDL_GameControllerClose(g_pad);
    if (g_ctx) {
        glDeleteTextures(PN_MATERIALS + 1, g_material_tex);
        SDL_GL_DeleteContext(g_ctx);
    }
    if (g_win) SDL_DestroyWindow(g_win);
    SDL_Quit();
}

int plat_running(void) { return g_running; }
void plat_request_quit(void) { g_running = 0; }
double plat_time(void) { return (double)SDL_GetPerformanceCounter() / (double)SDL_GetPerformanceFrequency(); }
int64_t plat_utc_time(void) { return (int64_t)time(NULL); }
int plat_local_time(int *hour, int *minute) {
    time_t now = time(NULL);
    struct tm tmv;
    if (now == (time_t)-1 || !localtime_r(&now, &tmv)) return -1;
    *hour = tmv.tm_hour;
    *minute = tmv.tm_min;
    return 0;
}
void plat_inject_buttons(uint32_t held) { g_inject = held; }
static int g_stick_on;
static float g_stick_x, g_stick_y;
void plat_inject_stick(int active, float ax, float ay) { g_stick_on = active; g_stick_x = ax; g_stick_y = ay; }
int plat_frame_index(void) { return g_frame; }

static float deadzone(float v) {
    if (v > -0.2f && v < 0.2f) return 0;
    return v > 0 ? (v - 0.2f) / 0.8f : (v + 0.2f) / 0.8f;
}

void plat_poll_input(Input *in) {
    SDL_Event e;
    const Uint8 *k;
    uint32_t h = 0;
    float ax = 0, ay = 0;
    while (SDL_PollEvent(&e)) {
        if (e.type == SDL_QUIT) g_running = 0;
        else if (e.type == SDL_KEYDOWN && e.key.keysym.sym == SDLK_ESCAPE) g_running = 0;
        else if (e.type == SDL_CONTROLLERDEVICEADDED && !g_pad) g_pad = SDL_GameControllerOpen(e.cdevice.which);
    }
    k = SDL_GetKeyboardState(NULL);
    if (k[SDL_SCANCODE_UP]) h |= BTN_UP;
    if (k[SDL_SCANCODE_DOWN]) h |= BTN_DOWN;
    if (k[SDL_SCANCODE_LEFT]) h |= BTN_LEFT;
    if (k[SDL_SCANCODE_RIGHT]) h |= BTN_RIGHT;
    if (k[SDL_SCANCODE_K] || k[SDL_SCANCODE_SPACE]) h |= BTN_CROSS;
    if (k[SDL_SCANCODE_L]) h |= BTN_CIRCLE;
    if (k[SDL_SCANCODE_J]) h |= BTN_SQUARE;
    if (k[SDL_SCANCODE_I]) h |= BTN_TRIANGLE;
    if (k[SDL_SCANCODE_Q]) h |= BTN_L;
    if (k[SDL_SCANCODE_E]) h |= BTN_R;
    if (k[SDL_SCANCODE_RETURN]) h |= BTN_START;
    if (k[SDL_SCANCODE_BACKSPACE] || k[SDL_SCANCODE_TAB]) h |= BTN_SELECT;
    if (k[SDL_SCANCODE_T]) h |= BTN_X_UP;
    if (k[SDL_SCANCODE_G]) h |= BTN_X_DOWN;
    if (k[SDL_SCANCODE_F]) h |= BTN_X_LEFT;
    if (k[SDL_SCANCODE_H]) h |= BTN_X_RIGHT;
    if (k[SDL_SCANCODE_A]) ax -= 1;
    if (k[SDL_SCANCODE_D]) ax += 1;
    if (k[SDL_SCANCODE_W]) ay -= 1;
    if (k[SDL_SCANCODE_S]) ay += 1;
    if (g_pad) {
        SDL_GameController *p = g_pad;
        float px, py;
        if (SDL_GameControllerGetButton(p, SDL_CONTROLLER_BUTTON_DPAD_UP)) h |= BTN_UP;
        if (SDL_GameControllerGetButton(p, SDL_CONTROLLER_BUTTON_DPAD_DOWN)) h |= BTN_DOWN;
        if (SDL_GameControllerGetButton(p, SDL_CONTROLLER_BUTTON_DPAD_LEFT)) h |= BTN_LEFT;
        if (SDL_GameControllerGetButton(p, SDL_CONTROLLER_BUTTON_DPAD_RIGHT)) h |= BTN_RIGHT;
        if (SDL_GameControllerGetButton(p, SDL_CONTROLLER_BUTTON_A)) h |= BTN_CROSS;
        if (SDL_GameControllerGetButton(p, SDL_CONTROLLER_BUTTON_B)) h |= BTN_CIRCLE;
        if (SDL_GameControllerGetButton(p, SDL_CONTROLLER_BUTTON_X)) h |= BTN_SQUARE;
        if (SDL_GameControllerGetButton(p, SDL_CONTROLLER_BUTTON_Y)) h |= BTN_TRIANGLE;
        if (SDL_GameControllerGetButton(p, SDL_CONTROLLER_BUTTON_LEFTSHOULDER)) h |= BTN_L;
        if (SDL_GameControllerGetButton(p, SDL_CONTROLLER_BUTTON_RIGHTSHOULDER)) h |= BTN_R;
        if (SDL_GameControllerGetButton(p, SDL_CONTROLLER_BUTTON_START)) h |= BTN_START;
        if (SDL_GameControllerGetButton(p, SDL_CONTROLLER_BUTTON_BACK)) h |= BTN_SELECT;
        px = deadzone(SDL_GameControllerGetAxis(p, SDL_CONTROLLER_AXIS_LEFTX) / 32767.0f);
        py = deadzone(SDL_GameControllerGetAxis(p, SDL_CONTROLLER_AXIS_LEFTY) / 32767.0f);
        if (px != 0 || py != 0) { ax = px; ay = py; }
    }
    h |= g_inject;
    if (g_stick_on) { ax = g_stick_x; ay = g_stick_y; }
    in->held = h;
    in->pressed = prof_check_toggle(h, h & ~g_prev_held);
    in->released = g_prev_held & ~h;
    g_prev_held = h;
    in->ax = ax < -1 ? -1 : ax > 1 ? 1 : ax;
    in->ay = ay < -1 ? -1 : ay > 1 ? 1 : ay;
}

/* ---- memory / files ---- */
void *plat_alloc_aligned(size_t size) {
    void *p = NULL;
    if (posix_memalign(&p, 16, size ? size : 16) != 0) return NULL;
    return p;
}
void plat_free_aligned(void *p) { free(p); }
void plat_cache_flush(const void *p, size_t size) { (void)p; (void)size; }

void *plat_load_file(const char *path, size_t *size_out) {
    FILE *f = fopen(path, "rb");
    long n;
    char *buf;
    if (!f) return NULL;
    fseek(f, 0, SEEK_END);
    n = ftell(f);
    fseek(f, 0, SEEK_SET);
    if (n < 0) { fclose(f); return NULL; }
    buf = plat_alloc_aligned((size_t)n + 1);
    if (!buf) { fclose(f); return NULL; }
    if (n > 0 && fread(buf, 1, (size_t)n, f) != (size_t)n) { fclose(f); plat_free_aligned(buf); return NULL; }
    buf[n] = 0;
    fclose(f);
    if (size_out) *size_out = (size_t)n;
    return buf;
}

/* ---- minimal PNG writer (stored deflate blocks) ---- */
static uint32_t crc_table[256];
static uint32_t png_crc(const uint8_t *p, size_t n, uint32_t c) {
    size_t i;
    if (!crc_table[1]) {
        uint32_t k, j, v;
        for (k = 0; k < 256; k++) {
            v = k;
            for (j = 0; j < 8; j++) v = (v & 1) ? 0xEDB88320u ^ (v >> 1) : v >> 1;
            crc_table[k] = v;
        }
    }
    for (i = 0; i < n; i++) c = crc_table[(c ^ p[i]) & 0xff] ^ (c >> 8);
    return c;
}
static void put32(uint8_t *p, uint32_t v) { p[0] = v >> 24; p[1] = v >> 16; p[2] = v >> 8; p[3] = v; }
static void png_chunk(FILE *f, const char *type, const uint8_t *data, uint32_t n) {
    uint8_t b[8];
    uint32_t c;
    put32(b, n);
    memcpy(b + 4, type, 4);
    fwrite(b, 1, 8, f);
    if (n) fwrite(data, 1, n, f);
    c = png_crc((const uint8_t *)type, 4, 0xffffffffu);
    c = png_crc(data, n, c) ^ 0xffffffffu;
    put32(b, c);
    fwrite(b, 1, 4, f);
}
static int write_png(const char *path, const uint8_t *rgb, int w, int h) {
    FILE *f = fopen(path, "wb");
    size_t raw_n = (size_t)(w * 3 + 1) * h, nblk = (raw_n + 65534) / 65535, zn = 2 + raw_n + nblk * 5 + 4, i, o = 0;
    uint8_t *raw, *z, ihdr[13];
    uint32_t a = 1, b = 0;
    int y;
    if (!f) return -1;
    raw = malloc(raw_n);
    z = malloc(zn);
    for (y = 0; y < h; y++) {
        raw[(size_t)y * (w * 3 + 1)] = 0;
        memcpy(raw + (size_t)y * (w * 3 + 1) + 1, rgb + (size_t)y * w * 3, (size_t)w * 3);
    }
    z[o++] = 0x78; z[o++] = 0x01;
    for (i = 0; i < raw_n; i += 65535) {
        size_t len = raw_n - i > 65535 ? 65535 : raw_n - i;
        z[o++] = (i + len >= raw_n) ? 1 : 0;
        z[o++] = len & 0xff; z[o++] = len >> 8;
        z[o++] = ~len & 0xff; z[o++] = (~len >> 8) & 0xff;
        memcpy(z + o, raw + i, len);
        o += len;
    }
    for (i = 0; i < raw_n; i++) { a = (a + raw[i]) % 65521; b = (b + a) % 65521; }
    put32(z + o, (b << 16) | a);
    o += 4;
    fwrite("\x89PNG\r\n\x1a\n", 1, 8, f);
    put32(ihdr, w); put32(ihdr + 4, h);
    ihdr[8] = 8; ihdr[9] = 2; ihdr[10] = ihdr[11] = ihdr[12] = 0;
    png_chunk(f, "IHDR", ihdr, 13);
    png_chunk(f, "IDAT", z, (uint32_t)o);
    png_chunk(f, "IEND", NULL, 0);
    fclose(f);
    free(raw);
    free(z);
    return 0;
}

static void screenshot(const char *path) {
    int w = SCR_W * g_scale, h = SCR_H * g_scale, y;
    uint8_t *px = malloc((size_t)w * h * 3), *flip = malloc((size_t)w * h * 3);
    glBindFramebufferEXT(GL_FRAMEBUFFER_EXT, g_fbo);
    glPixelStorei(GL_PACK_ALIGNMENT, 1);
    glReadPixels(0, 0, w, h, GL_RGB, GL_UNSIGNED_BYTE, px);
    for (y = 0; y < h; y++) memcpy(flip + (size_t)y * w * 3, px + (size_t)(h - 1 - y) * w * 3, (size_t)w * 3);
    if (write_png(path, flip, w, h) == 0) plat_log("screenshot: %s", path);
    else plat_log("screenshot: cannot write %s", path);
    free(px);
    free(flip);
}

/* ---- frame ---- */
void plat_frame_begin(uint32_t c) {
    g_t_begin = plat_time();
    if (g_t_end > 0) prof_add_time(PROF_UPDATE, g_t_begin - g_t_end);
    glBindFramebufferEXT(GL_FRAMEBUFFER_EXT, g_fbo);
    glViewport(0, 0, SCR_W * g_scale, SCR_H * g_scale);
    glDepthMask(GL_TRUE);
    glClearColor((c & 0xff) / 255.0f, ((c >> 8) & 0xff) / 255.0f, ((c >> 16) & 0xff) / 255.0f, 1.0f);
    glClearDepth(1.0);
    glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
}

void plat_frame_end(void) {
    int dw, dh;
    double t0, t1, now;
    if (!g_win) {
        if (++g_frame >= g_max_frames) g_running = 0;
        SDL_Delay(1000 / 60);    /* give the audio callback time to consume queued effects */
        return;
    }
    prof_hud_draw();
    t0 = plat_time();
    prof_add_time(PROF_DRAW, t0 - g_t_begin);
    if (g_perf_every > 0 || g_prof_overlay) glFinish();   /* GPU time (only when measuring: it stalls) */
    t1 = plat_time();
    prof_add_time(PROF_GPU, t1 - t0);
    g_frame++;
    if (g_shot && getenv("PN_SHOTS")) {   /* PN_SHOTS="60,240": also capture <shot>_<frame>.png at those frames */
        const char *e = getenv("PN_SHOTS");
        while (*e) {
            int f = atoi(e);
            if (f == g_frame) {
                char path[512];
                const char *dot = strrchr(g_shot, '.');
                int stem = dot ? (int)(dot - g_shot) : (int)strlen(g_shot);
                snprintf(path, sizeof(path), "%.*s_%04d.png", stem, g_shot, f);
                screenshot(path);
            }
            while (*e && *e != ',') e++;
            if (*e == ',') e++;
        }
    }
    if (g_max_frames > 0 && g_frame >= g_max_frames) {
        if (g_shot) screenshot(g_shot);
        g_running = 0;
    }
    SDL_GL_GetDrawableSize(g_win, &dw, &dh);
    glBindFramebufferEXT(GL_READ_FRAMEBUFFER_EXT, g_fbo);
    glBindFramebufferEXT(GL_DRAW_FRAMEBUFFER_EXT, 0);
    glBlitFramebufferEXT(0, 0, SCR_W * g_scale, SCR_H * g_scale, 0, 0, dw, dh, GL_COLOR_BUFFER_BIT, GL_NEAREST);
    SDL_GL_SwapWindow(g_win);
    now = plat_time();
    prof_add_time(PROF_VBLANK, now - t1);
    if (g_t_end > 0) prof_add_time(PROF_FRAME, now - g_t_end);
    g_t_end = now;
    prof_frame();
    if (g_perf_every > 0 && g_frame % g_perf_every == 0) {
        char buf[512];
        prof_window_line(buf, (int)sizeof(buf));
        plat_log("%s", buf);
    }
}

/* ---- render ---- */
static void load_modelview(void) {
    glMatrixMode(GL_MODELVIEW);
    glLoadMatrixf(g_view);
    if (g_have_model) glMultMatrixf(g_model);
}
void r_set_projection(const float m[16]) {
    memcpy(g_proj, m, sizeof(g_proj));
    glMatrixMode(GL_PROJECTION);
    glLoadMatrixf(m);
}
void r_set_view(const float m[16]) { memcpy(g_view, m, sizeof(g_view)); load_modelview(); }
void r_set_model(const float *m) {
    g_have_model = m != NULL;
    if (m) memcpy(g_model, m, sizeof(g_model));
    load_modelview();
}
void r_begin_2d(void) {
    float o[16] = {2.0f / SCR_W, 0, 0, 0, 0, -2.0f / SCR_H, 0, 0, 0, 0, -1, 0, -1, 1, 0, 1};
    float id[16] = {1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1};
    r_set_projection(o);
    g_have_model = 0;
    r_set_view(id);
    r_depth(0);
    r_fog(0, 0, 0, 0);
    r_blend(1);
    r_cull(0);
}
void r_depth(int on) {
    if (on) { glEnable(GL_DEPTH_TEST); glDepthMask(GL_TRUE); }
    else { glDisable(GL_DEPTH_TEST); glDepthMask(GL_FALSE); }
}
void r_world_light(uint32_t abgr) {
    static uint32_t current = UINT32_MAX;
    if (current == abgr) return;
    if (abgr == UINT32_MAX) {
        glDisable(GL_LIGHTING);
        glDisable(GL_COLOR_MATERIAL);
    } else {
        const GLfloat rgb[4] = {(abgr & 255) / 255.0f, ((abgr >> 8) & 255) / 255.0f,
                                ((abgr >> 16) & 255) / 255.0f, 1.0f};
        glLightModelfv(GL_LIGHT_MODEL_AMBIENT, rgb);
        if (current == UINT32_MAX) {
            glColorMaterial(GL_FRONT_AND_BACK, GL_AMBIENT);
            glEnable(GL_COLOR_MATERIAL);
            glEnable(GL_LIGHTING);
        }
    }
    current = abgr;
}
void r_fog(int on, float start, float end, uint32_t c) {
    if (on) {
        float col[4] = {(c & 0xff) / 255.0f, ((c >> 8) & 0xff) / 255.0f, ((c >> 16) & 0xff) / 255.0f, 1.0f};
        glFogf(GL_FOG_START, start);
        glFogf(GL_FOG_END, end);
        glFogfv(GL_FOG_COLOR, col);
        glEnable(GL_FOG);
    } else glDisable(GL_FOG);
}
void r_blend(int on) { if (on) glEnable(GL_BLEND); else glDisable(GL_BLEND); }
void r_blend_add(int on) {
    if (on) {
        glEnable(GL_BLEND);
        glBlendFunc(GL_SRC_ALPHA, GL_ONE);
        glDepthMask(GL_FALSE);
    } else {
        glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA);
        glDepthMask(GL_TRUE);
        glDisable(GL_BLEND);
    }
}
void r_depth_write(int on) { glDepthMask(on ? GL_TRUE : GL_FALSE); }
void r_cull(int on) { if (on) glEnable(GL_CULL_FACE); else glDisable(GL_CULL_FACE); }

void r_draw_tris(const Vertex *v, int n, int flags) {
    (void)flags;
    if (n < 3) return;
    glInterleavedArrays(GL_C4UB_V3F, 0, v);
    glDrawArrays(GL_TRIANGLES, 0, n);
}
void r_draw_lines(const Vertex *v, int n, int flags) {
    (void)flags;
    if (n < 2) return;
    glInterleavedArrays(GL_C4UB_V3F, 0, v);
    glDrawArrays(GL_LINES, 0, n);
}
int r_mesh_format(void) {
    static int fmt = -1;
    if (fmt < 0) fmt = getenv("PN_MESH16") && atoi(getenv("PN_MESH16")) ? MESH_S16 : MESH_F32;
    return fmt;
}
void r_draw_mesh(const void *v, int n, int fmt, const float o[3], const float s[3]) {
    static Vertex *tmp;
    static int cap;
    if (n < 3) return;
    if (fmt == MESH_S16) {           /* verification path: decode on the CPU, draw as floats */
        float m[16];
        if (n > cap) { free(tmp); cap = n + 4096; tmp = malloc((size_t)cap * sizeof(Vertex)); }
        mesh_decode(fmt, tmp, v, (uint32_t)n, o, s);
        mesh_matrix(m, o, s);
        (void)m;                     /* decoded positions are already in zone metres */
        glInterleavedArrays(GL_C4UB_V3F, 0, tmp);
    } else glInterleavedArrays(GL_C4UB_V3F, 0, v);
    glDrawArrays(GL_TRIANGLES, 0, n);
}

uint64_t r_materials_upload(const PntxSet *set) {
    uint32_t rgba[128 * 64];
    uint64_t available = 0;
    unsigned id;
    for (id = 1; id <= PN_MATERIALS; id++) {
        const PntxMaterial *m = &set->material[id];
        GLuint *tex = &g_material_tex[id];
        unsigned l;
        if (!m->levels) continue;
        while (glGetError() != GL_NO_ERROR) {}
        glGenTextures(1, tex);
        if (!*tex) continue;
        glBindTexture(GL_TEXTURE_2D, *tex);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_REPEAT);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_REPEAT);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAX_LEVEL, m->levels - 1);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, m->levels > 1 ? GL_LINEAR_MIPMAP_LINEAR : GL_LINEAR);   /* trilinear: no mip band lines */
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
        for (l = 0; l < m->levels; l++) {
            ptx_expand(m, l, rgba);
            glTexImage2D(GL_TEXTURE_2D, l, GL_RGBA8, m->mip[l].width, m->mip[l].height,
                         0, GL_RGBA, GL_UNSIGNED_BYTE, rgba);
        }
        if (glGetError() == GL_NO_ERROR) available |= UINT64_C(1) << (id - 1);
        else {
            glDeleteTextures(1, tex);
            *tex = 0;
            plat_log("gfx: could not upload material %u", id);
        }
    }
    return available;
}

void r_material_bind(unsigned id) {
    if (!id) {
        glDisable(GL_TEXTURE_2D);
        return;
    }
    glEnable(GL_TEXTURE_2D);
    glBindTexture(GL_TEXTURE_2D, g_material_tex[id]);
    glTexEnvi(GL_TEXTURE_ENV, GL_TEXTURE_ENV_MODE, GL_MODULATE);
}

int r_draw_material_tris(const TVertex *v, int n) {
    glInterleavedArrays(GL_T2F_C4UB_V3F, 0, v);
    glDrawArrays(GL_TRIANGLES, 0, n);
    return n;
}

int r_draw_material_mesh(const void *v, int n, int fmt, const float o[3], const float s[3]) {
    static TVertex decoded[1536];
    int total = n;
    if (fmt == MESH_TF32) r_draw_material_tris(v, n);
    else {
        const char *p = v;
        int stride = mesh_tvsize(fmt);
        while (n > 0) {
            int count = n > 1536 ? 1536 : n;
            mesh_decode_tex(fmt, decoded, p, count, o, s);
            r_draw_material_tris(decoded, count);
            p += (size_t)count * stride;
            n -= count;
        }
    }
    return total;
}

void r_font_texture(const uint32_t *rgba) {
    if (!g_font_tex) glGenTextures(1, &g_font_tex);
    glBindTexture(GL_TEXTURE_2D, g_font_tex);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
    glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, 128, 64, 0, GL_RGBA, GL_UNSIGNED_BYTE, rgba);
}
void r_draw_text_tris(const TVertex *v, int n) {
    if (n < 3 || !g_font_tex) return;
    glEnable(GL_TEXTURE_2D);
    glBindTexture(GL_TEXTURE_2D, g_font_tex);
    glTexEnvi(GL_TEXTURE_ENV, GL_TEXTURE_ENV_MODE, GL_MODULATE);
    glInterleavedArrays(GL_T2F_C4UB_V3F, 0, v);
    glDrawArrays(GL_TRIANGLES, 0, n);
    glDisable(GL_TEXTURE_2D);
}

int plat_mkdir(const char *path) {
    struct stat st;
    if (stat(path, &st) == 0) return S_ISDIR(st.st_mode) ? 0 : -1;
    return mkdir(path, 0777) == 0 ? 0 : -1;
}

int plat_write_file(const char *path, const void *data, size_t size) {
    return pn_write_file_atomic(path, data, size, (size_t)-1);   /* temp file + rename */
}

struct PlatFile { FILE *f; int pending, result; };
PlatFile *plat_fopen(const char *path) {
    FILE *f = fopen(path, "rb");
    PlatFile *pf;
    if (!f) return NULL;
    pf = calloc(1, sizeof(*pf));
    if (!pf) { fclose(f); return NULL; }
    pf->f = f;
    return pf;
}
int plat_fread_at(PlatFile *f, uint32_t offset, void *dst, uint32_t size) {
    if (!f || fseek(f->f, (long)offset, SEEK_SET) != 0) return -1;
    return (int)fread(dst, 1, size, f->f);
}
/* Desktop disks are fast: the "async" read happens at once and poll reports it. */
int plat_fread_async(PlatFile *f, uint32_t offset, void *dst, uint32_t size) {
    if (!f) return -1;
    f->result = plat_fread_at(f, offset, dst, size);
    f->pending = 1;
    return f->result < 0 ? -1 : 0;
}
int plat_fread_poll(PlatFile *f, int wait) {
    (void)wait;
    if (!f || !f->pending) return -1;
    f->pending = 0;
    return f->result;
}
void plat_fclose(PlatFile *f) {
    if (!f) return;
    fclose(f->f);
    free(f);
}
void plat_exe_dir(const char *argv0, char *out, size_t n) {
    const char *slash = argv0 ? strrchr(argv0, '/') : NULL;
    size_t len = slash ? (size_t)(slash - argv0 + 1) : 0;
    if (len >= n) len = n - 1;
    if (len) memcpy(out, argv0, len);
    out[len] = 0;
}

/* ---- offscreen render target (minimap): a GL texture behind its own FBO ---- */
static GLuint g_tgt_fbo, g_tgt_tex;
int r_target_begin(void) {
    static const float o[16] = {2.0f / R_TARGET_SIZE, 0, 0, 0, 0, -2.0f / R_TARGET_SIZE, 0, 0, 0, 0, -1, 0, -1, 1, 0, 1};
    static const float id[16] = {1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1};
    if (!g_win) return 0;
    if (!g_tgt_fbo) {
        glGenTextures(1, &g_tgt_tex);
        glBindTexture(GL_TEXTURE_2D, g_tgt_tex);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
        glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, R_TARGET_SIZE, R_TARGET_SIZE, 0, GL_RGBA, GL_UNSIGNED_BYTE, NULL);
        glGenFramebuffersEXT(1, &g_tgt_fbo);
        glBindFramebufferEXT(GL_FRAMEBUFFER_EXT, g_tgt_fbo);
        glFramebufferTexture2DEXT(GL_FRAMEBUFFER_EXT, GL_COLOR_ATTACHMENT0_EXT, GL_TEXTURE_2D, g_tgt_tex, 0);
        if (glCheckFramebufferStatusEXT(GL_FRAMEBUFFER_EXT) != GL_FRAMEBUFFER_COMPLETE_EXT) {
            plat_log("minimap FBO incomplete");
            glBindFramebufferEXT(GL_FRAMEBUFFER_EXT, g_fbo);
            glDeleteFramebuffersEXT(1, &g_tgt_fbo);
            g_tgt_fbo = 0;
            return 0;
        }
    }
    glBindFramebufferEXT(GL_FRAMEBUFFER_EXT, g_tgt_fbo);
    glViewport(0, 0, R_TARGET_SIZE, R_TARGET_SIZE);
    r_set_projection(o);
    g_have_model = 0;
    r_set_view(id);
    r_depth(0);
    r_fog(0, 0, 0, 0);
    r_blend(0);
    r_cull(0);
    glDisable(GL_TEXTURE_2D);
    return 1;
}

void r_target_end(void) {
    glBindFramebufferEXT(GL_FRAMEBUFFER_EXT, g_fbo);
    glViewport(0, 0, SCR_W * g_scale, SCR_H * g_scale);
}

void r_draw_target_tris(const TVertex *v, int n) {
    static TVertex flip[192];
    int i;
    if (n < 3 || !g_tgt_tex) return;
    glEnable(GL_TEXTURE_2D);
    glBindTexture(GL_TEXTURE_2D, g_tgt_tex);
    glTexEnvi(GL_TEXTURE_ENV, GL_TEXTURE_ENV_MODE, GL_MODULATE);
    while (n >= 3) {   /* GL texture rows start at the bottom of the viewport: flip v */
        int k = n > 192 ? 192 : n - n % 3;
        for (i = 0; i < k; i++) { flip[i] = v[i]; flip[i].v = 1.0f - v[i].v; }
        glInterleavedArrays(GL_T2F_C4UB_V3F, 0, flip);
        glDrawArrays(GL_TRIANGLES, 0, k);
        v += k;
        n -= k;
    }
    glDisable(GL_TEXTURE_2D);
}
