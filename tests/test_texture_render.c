#include "../src/core/mat.h"
#include "../src/world3d/daylight.h"
#include "../src/world3d/wrender.h"
#include "../src/data/textures.h"
#define GL_GLEXT_PROTOTYPES
#include <SDL_opengl.h>
#ifdef __APPLE__
#include <OpenGL/OpenGL.h>
#endif
#include <math.h>
#include <stdio.h>

App g_app;
void prof_hud_draw(void) {}

typedef struct {
    double luminance, rgb[3];
} Average;

#ifdef __APPLE__
/* CGL can render into a framebuffer without a WindowServer session. */
static CGLContextObj context;
static GLuint framebuffer, color_buffer;

static int init_render(void) {
    const CGLPixelFormatAttribute attrs[] = {kCGLPFAAllowOfflineRenderers, 0};
    CGLPixelFormatObj format;
    GLint count;
    CGLError error = CGLChoosePixelFormat(attrs, &format, &count);
    if (error != kCGLNoError || !format) return -1;
    error = CGLCreateContext(format, NULL, &context);
    CGLDestroyPixelFormat(format);
    if (error != kCGLNoError || CGLSetCurrentContext(context) != kCGLNoError) return -1;

    glGenFramebuffersEXT(1, &framebuffer);
    glBindFramebufferEXT(GL_FRAMEBUFFER_EXT, framebuffer);
    glGenRenderbuffersEXT(1, &color_buffer);
    glBindRenderbufferEXT(GL_RENDERBUFFER_EXT, color_buffer);
    glRenderbufferStorageEXT(GL_RENDERBUFFER_EXT, GL_RGBA8, SCR_W, SCR_H);
    glFramebufferRenderbufferEXT(GL_FRAMEBUFFER_EXT, GL_COLOR_ATTACHMENT0_EXT, GL_RENDERBUFFER_EXT, color_buffer);
    return glCheckFramebufferStatusEXT(GL_FRAMEBUFFER_EXT) == GL_FRAMEBUFFER_COMPLETE_EXT ? 0 : -1;
}

static void clear_render(void) {
    glViewport(0, 0, SCR_W, SCR_H);
    glClearColor(0, 1, 0, 1);
    glClear(GL_COLOR_BUFFER_BIT);
}

static void shutdown_render(void) {
    glDeleteRenderbuffersEXT(1, &color_buffer);
    glDeleteFramebuffersEXT(1, &framebuffer);
    CGLSetCurrentContext(NULL);
    CGLDestroyContext(context);
}
#else
static int init_render(void) {
    const PlatOpts opts = {.hidden = 1, .scale = 1, .frames = 1};
    return plat_init(&opts);
}

static void clear_render(void) { plat_frame_begin(0xff00ff00); }
static void shutdown_render(void) { plat_shutdown(); }
#endif

static int render(ChunkCache *cache, Average avg[2]) {
    static uint8_t pixels[SCR_H][SCR_W][4];
    static const float view[16] = {1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, -8, -4, -28, 1};
    static const float proj[16] = {.125f, 0, 0, 0, 0, .25f, 0, 0, 0, 0, -.02f, 0, 0, 0, -1, 1};
    const float eye[] = {8, 4, 28};
    const double weights[] = {.2126, .7152, .0722};
    double linear[256];
    float clip[16], planes[6][4];
    int x, y, k;
    for (x = 0; x < 256; x++) {
        double c = x / 255.0;
        linear[x] = c <= .04045 ? c / 12.92 : pow((c + .055) / 1.055, 2.4);
    }
    mat_mul(clip, proj, view);
    mat_frustum_planes(clip, planes);
    clear_render();
    r_set_projection(proj);
    r_set_view(view);
    r_world_light(daylight_state()->world_light);
    wr_draw(cache, eye, planes, WR_NEAR_PAD, 0);
    glReadPixels(0, 0, SCR_W, SCR_H, GL_RGBA, GL_UNSIGNED_BYTE, pixels);
    if (glGetError() != GL_NO_ERROR) return -1;
    for (y = 0; y < SCR_H; y++) {
        for (x = 0; x < SCR_W; x++) {
            Average *panel = &avg[x / (SCR_W / 2)];
            for (k = 0; k < 3; k++) {
                panel->rgb[k] += pixels[y][x][k];
                panel->luminance += weights[k] * linear[pixels[y][x][k]];
            }
        }
    }
    for (x = 0; x < 2; x++) {
        avg[x].luminance /= SCR_H * (SCR_W / 2);
        for (k = 0; k < 3; k++) avg[x].rgb[k] /= SCR_H * (SCR_W / 2);
    }
    return 0;
}

static int compare(const char *label, const Average on[2], const Average fallback[2]) {
    int i, k, ok = 1;
    for (i = 0; i < 2; i++) {
        double error = fabs(fallback[i].luminance - on[i].luminance) / on[i].luminance;
        printf("%s material %d: luminance %.4f -> %.4f (%.2f%% difference)\n",
               label, i == 0 ? 2 : 64, on[i].luminance, fallback[i].luminance, 100 * error);
        ok &= error <= .05 && on[i].rgb[0] > 20 && on[i].rgb[2] > 20;
        for (k = 0; k < 3; k++) ok &= fabs(on[i].rgb[k] - fallback[i].rgb[k]) <= 2;
    }
    return ok;
}

int main(int argc, char **argv) {
    static ChunkCache cache;
    static PntxSet set;
    const int range[] = {0, 0, 0, 0};
    uint32_t companion[PN_MATERIALS];
    char path[512], error[128];
    uint64_t available;
    void *blob;
    int mode, ok = 1;
    if (argc != 2) {
        fprintf(stderr, "Usage: %s <coverage fixture directory>\n", argv[0]);
        return 2;
    }
    if (init_render() != 0) {
        fprintf(stderr, "Could not initialize the OpenGL render fixture\n");
        return 1;
    }
    snprintf(path, sizeof(path), "%s/panels.pak", argv[1]);
    if (cc_open(&cache, path, 128, range, 1024 * 1024, error, sizeof(error)) != 0) {
        fprintf(stderr, "Open render fixture: %s\n", error);
        return 1;
    }
    cache.near_load = 90;
    if (cc_stream(&cache, 8, 28, 90, 1, 1) != 1) return 1;
    snprintf(path, sizeof(path), "%s/panels.ptx", argv[1]);
    blob = ptx_load(&set, path);
    if (!blob) return 1;
    available = r_materials_upload(&set);
    if (available != (UINT64_C(2) | (UINT64_C(1) << 63))) return 1;
    snprintf(path, sizeof(path), "%s/panels.mean", argv[1]);
    if (ptx_load_means(companion, path) != 0) return 1;

    g_app.cfg.near_dist = 90;
    for (mode = 0; mode < 2; mode++) {
        Average on[2] = {0}, off[2] = {0}, mixed[2] = {0}, missing[2] = {0};
        daylight_mode_set(mode ? DAYLIGHT_NIGHT : DAYLIGHT_DAY);
        g_app.cfg.textures = 1;
        wr_set_materials(available);
        wr_set_material_means(set.mean_rgb);
        if (render(&cache, on) != 0) return 1;
        g_app.cfg.textures = 0;
        if (render(&cache, off) != 0) return 1;
        g_app.cfg.textures = 1;
        wr_set_materials(available & ~UINT64_C(2));
        if (render(&cache, mixed) != 0) return 1;
        wr_set_materials(0);
        wr_set_material_means(companion);
        if (render(&cache, missing) != 0) return 1;
        ok &= compare(mode ? "Night, textures off" : "Day, textures off", on, off);
        ok &= compare(mode ? "Night, mixed sampling" : "Day, mixed sampling", on, mixed);
        ok &= compare(mode ? "Night, pack missing" : "Day, pack missing", on, missing);
    }
    plat_free_aligned(blob);
    cc_close(&cache);
    shutdown_render();
    if (!ok) fprintf(stderr, "Fallback exceeded 5%% luminance or 2 RGB levels of difference\n");
    return !ok;
}
