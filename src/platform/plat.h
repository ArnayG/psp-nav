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

/* Textured vertex: matches GU_TEXTURE_32BITF|GU_COLOR_8888|GU_VERTEX_32BITF and GL_T2F_C4UB_V3F. */
typedef struct { float u, v; uint32_t abgr; float x, y, z; } TVertex; /* 24 B */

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
} PlatOpts;

int    plat_init(const PlatOpts *o);   /* 0 = ok */
void   plat_shutdown(void);
int    plat_running(void);             /* 0 once the user asked to quit (window close / HOME exit) */
void   plat_request_quit(void);
double plat_time(void);                /* seconds, monotonic */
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
/* Write a whole file (create/truncate). 0 = ok. */
int    plat_write_file(const char *path, const void *data, size_t size);
/* Random-access reads (PSP: sceIoOpen/sceIoLseek/sceIoRead; desktop: stdio). NULL if missing. */
typedef struct PlatFile PlatFile;
PlatFile *plat_fopen(const char *path);
int    plat_fread_at(PlatFile *f, uint32_t offset, void *dst, uint32_t size); /* bytes read, <0 error */
void   plat_fclose(PlatFile *f);
/* Asynchronous read (PSP: sceIoLseek + sceIoReadAsync; desktop: reads at once). One read in flight per
 * file. plat_fread_poll returns the byte count once done, -2 while pending, -1 on error; wait = 1 blocks. */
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
void r_set_projection(const float m[16]);
void r_set_view(const float m[16]);
void r_set_model(const float *m);            /* NULL = identity */
void r_begin_2d(void);                       /* ortho 480x272 y-down, depth off, fog off, blend on */
void r_depth(int on);                        /* depth test + write */
void r_fog(int on, float start, float end, uint32_t abgr);
void r_blend(int on);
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
/* Font texture: 128x64 RGBA8888 (alpha mask), uploaded once. Then textured triangles use it. */
void r_font_texture(const uint32_t *rgba128x64);
void r_draw_text_tris(const TVertex *v, int n);

#endif
