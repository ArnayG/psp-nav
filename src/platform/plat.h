/* Platform layer: one API, two backends (platform/psp = sceGu/sceCtrl, platform/desktop = SDL2 + GL).
 *
 * Matrices are float[16], column-major (OpenGL convention); see core/mat.h.
 * Coordinates for 2D drawing: 0..480 x 0..272, y down (set by r_begin_2d()).
 *
 * Vertex pointers passed to r_draw_* fall into two classes:
 *   - transient (stack/scratch, rewritten next frame): pass flags=0, the backend copies them
 *     (PSP: into display-list memory via sceGuGetMemory).
 *   - persistent (cached meshes): pass R_PERSIST. The caller guarantees the memory stays valid and
 *     unchanged until the end of the frame and has called plat_cache_flush() after writing it.
 */
#ifndef PN_PLAT_H
#define PN_PLAT_H
#include <stddef.h>
#include <stdint.h>
#include "../data/formats.h" /* Vertex {u32 abgr; float x,y,z} */

#define SCR_W 480
#define SCR_H 272

/* ---- buttons (PSP names) ---- */
enum {
    BTN_UP = 1 << 0, BTN_DOWN = 1 << 1, BTN_LEFT = 1 << 2, BTN_RIGHT = 1 << 3,
    BTN_CROSS = 1 << 4, BTN_CIRCLE = 1 << 5, BTN_SQUARE = 1 << 6, BTN_TRIANGLE = 1 << 7,
    BTN_L = 1 << 8, BTN_R = 1 << 9, BTN_START = 1 << 10, BTN_SELECT = 1 << 11,
    /* desktop-only extras for the 'fixed' GPS backend (IJKL); always 0 on PSP */
    BTN_X_UP = 1 << 16, BTN_X_DOWN = 1 << 17, BTN_X_LEFT = 1 << 18, BTN_X_RIGHT = 1 << 19
};
typedef struct {
    uint32_t held, pressed, released;
    float ax, ay;           /* analog stick, -1..1, dead-zoned; +x right, +y down */
} Input;

typedef struct {
    int frames;             /* >0: quit after N frames (desktop automation) */
    const char *screenshot; /* desktop: write PNG of the last frame before quitting */
    int scale;              /* desktop window scale, 0 = auto */
    int hidden;             /* desktop: don't show the window (still renders) */
    int headless;           /* desktop: scripted frames without a display */
} PlatOpts;

int    plat_init(const PlatOpts *o);   /* 0 = ok */
void   plat_shutdown(void);
int    plat_running(void);             /* 0 once the user asked to quit (window close / HOME exit) */
void   plat_request_quit(void);
double plat_time(void);                /* seconds, monotonic */
int64_t plat_utc_time(void);           /* Unix seconds, -1 if unavailable */
/* Wall clock in the device's local time zone: 0 = ok (hour 0..23, minute 0..59), -1 unavailable. */
int    plat_local_time(int *hour, int *minute);
void   plat_poll_input(Input *in);
void   plat_log(const char *fmt, ...);
const char *plat_name(void);

/* Inject synthetic input for automation (desktop); held mask is OR-ed into the next polls. */
void   plat_inject_buttons(uint32_t held);
/* Inject an analog stick position for automation: while active, it replaces the stick reading. */
void   plat_inject_stick(int active, float ax, float ay);

/* ---- memory / files ---- */
void  *plat_alloc_aligned(size_t size);      /* 16-byte aligned */
void   plat_free_aligned(void *p);
void   plat_cache_flush(const void *p, size_t size); /* PSP: D-cache writeback; desktop: no-op */
/* Load a whole file into a 16-byte aligned buffer (+1 zero byte). Returns NULL if missing. */
void  *plat_load_file(const char *path, size_t *size_out);
/* Replace a whole file atomically: the data goes to "<path>.tmp", which is renamed over path only once
 * it is completely written, so a failed or short write leaves the previous file readable. 0 = ok. */
int    plat_write_file(const char *path, const void *data, size_t size);
/* Create a directory (parent must exist). 0 = created or already there. */
int    plat_mkdir(const char *path);
/* Random-access reads (PSP: sceIoOpen/sceIoLseek/sceIoRead; desktop: stdio). NULL if missing. */
typedef struct PlatFile PlatFile;
PlatFile *plat_fopen(const char *path);
int    plat_fread_at(PlatFile *f, uint32_t offset, void *dst, uint32_t size); /* bytes read, <0 error */
void   plat_fclose(PlatFile *f);
/* Asynchronous read (PSP: background seek/read; desktop: reads at once). One read in flight per
 * file. On PSP dst must come from plat_alloc_aligned and stay live through collection. Poll returns
 * the byte count once done, -2 while pending and -1 on error. wait = 1 blocks. */
int    plat_fread_async(PlatFile *f, uint32_t offset, void *dst, uint32_t size);
int    plat_fread_poll(PlatFile *f, int wait);
/* Directory containing the executable (argv[0]), with trailing '/'; "" if unknown. */
void   plat_exe_dir(const char *argv0, char *out, size_t n);

/* ---- frame ---- */
void plat_frame_begin(uint32_t clear_abgr);
void plat_frame_end(void);   /* present + vsync; on desktop also handles --frames/--screenshot */
int  plat_frame_index(void);

/* ---- render ---- */
#define R_PERSIST 1
#define R_DRAW_MAX_VERTICES 65535 /* PSP GE vertex count field */
void r_set_projection(const float m[16]);
void r_set_view(const float m[16]);
void r_set_model(const float *m);            /* NULL = identity */
void r_begin_2d(void);                       /* ortho 480x272 y-down, depth off, fog off, blend on */
void r_depth(int on);                        /* depth test + write */
void r_world_light(uint32_t abgr);         /* vertex RGB multiplier; white disables it */
void r_fog(int on, float start, float end, uint32_t abgr);
void r_blend(int on);
/* Additive glow pass: blend on with dst += src * alpha, depth test kept, depth writes off. r_blend_add(0)
 * restores the normal alpha blend function and depth writes (blending is left off). */
void r_blend_add(int on);
void r_depth_write(int on);                 /* depth writes on/off (the test stays as r_depth set it) */
void r_cull(int on);                         /* backface culling of CCW-front tris (off by default) */
void r_draw_tris(const Vertex *v, int n, int flags);
void r_draw_lines(const Vertex *v, int n, int flags);
/* Cached static meshes (world3d/mesh.h formats). r_mesh_format() is the backend's preferred format:
 * MESH_S16 (8 B: rgb565 + s16 xyz, decoded by the model matrix T(o)*S(s)) on the PSP, MESH_F32 (Vertex)
 * on desktop (PN_MESH16=1 switches desktop to S16 to check the encoding). r_draw_mesh draws persistent,
 * flushed triangles; with MESH_S16 it replaces the model matrix (call r_set_model() afterwards to set
 * your own; for MESH_F32 the current model matrix applies). */
int  r_mesh_format(void);
void r_draw_mesh(const void *v, int n, int fmt, const float o[3], const float s[3]);
struct PntxSet;
/* Returns the available material IDs as bits indexed by (ID - 1). The set's blob must
 * stay live until the backend has finished rendering. Material 0 disables texturing. */
uint64_t r_materials_upload(const struct PntxSet *set);
void r_material_bind(unsigned id);
/* Returns the number of vertices submitted. */
int r_draw_material_mesh(const void *v, int n, int fmt, const float o[3], const float s[3]);
int r_draw_material_tris(const TVertex *v, int n);
#ifdef __PSP__
/* Aligned storage for one non-indexed draw and return, built during chunk load. */
#define R_MATERIAL_CALL_BYTES 32
void r_build_material_call(void *list, const void *v, int n, int fmt);
int r_draw_material_call(const void *list, int n, int stride, int fmt, const float o[3], const float s[3]);
/* MESH_S16 morph pairs (two vertices per drawn vertex) blended by the GE: (1 - t) * first + t * second
 * (GU_VERTICES(2), sceGuMorphWeight). Persistent, flushed memory; replaces the model matrix like r_draw_mesh. */
void r_draw_mesh_morph(const void *pairs, int n, int fmt, const float o[3], const float s[3], float t);
#endif
/* Font texture: 128x64 RGBA8888 (alpha mask), uploaded once. Then textured triangles use it. */
void r_font_texture(const uint32_t *rgba128x64);
void r_draw_text_tris(const TVertex *v, int n);
/* One small offscreen render target (the minimap), R_TARGET_SIZE square, RGBA8888. PSP: 64 KB of VRAM
 * right after the depth buffer; desktop: a GL texture behind an FBO. r_target_begin() redirects drawing
 * into it with a 2D ortho projection 0..R_TARGET_SIZE (y down), depth/fog/blend/cull off, and returns 1
 * (0 = unsupported, nothing changed). Draw with r_draw_tris and friends, then r_target_end() returns to
 * the screen buffer (call r_begin_2d()/d2_begin() afterwards: the matrices are not restored).
 * r_draw_target_tris() draws textured with the target: uv (0,0) = top-left as drawn, the vertex colour
 * modulates RGB and the vertex alpha is the opacity (the target's own alpha is ignored). */
#define R_TARGET_SIZE 128
int  r_target_begin(void);
void r_target_end(void);
void r_draw_target_tris(const TVertex *v, int n);

#endif
