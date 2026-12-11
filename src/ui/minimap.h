/* 3D-mode minimap (top right): the zone's 2D region vector tiles (roads, paths, buildings, water, parks)
 * plus pins for landmarks, homes, universities, parked cars and the go-to target.
 *
 * Rendering: the map is drawn north-up into a 128x128 offscreen texture (PSP: VRAM, 64 KB right after
 * the depth buffer; desktop: a GL texture behind an FBO). The texture covers MM_TEX_SCALE x the visible
 * radius around a centre point and is only redrawn when the player has moved away from that centre or the
 * zoom changed (mm_needs_refresh). Every frame the circle is a textured triangle fan whose UVs are
 * rotated by the camera heading and shifted by the player offset, so turning and walking cost nothing.
 *
 * Coordinates: zone metres, +x east, +z south; headings in degrees clockwise from north (as world.c). */
#ifndef PN_MINIMAP_H
#define PN_MINIMAP_H

enum { MINIMAP_OFF, MINIMAP_HEADING, MINIMAP_NORTH, MINIMAP_MODES };   /* [ui] minimap = off | on | northup */

typedef struct {
    int zi;          /* zone index into g_app.zones */
    float x, z;      /* player (or car) position, zone metres */
    float facing;    /* direction the player/car faces */
    float view;      /* camera heading: heading-up rotates the map by this */
    int live;        /* 1 = live GPS, 0 = free roam (indicator in the frame) */
    int pres;        /* PRES_* (core/presence.h): the pill under the disc says LIVE / FREE / VISIT */
    int real_on;     /* your real (GPS) position is in this zone: a blue dot, or a blue rim arrow off the disc */
    float rx, rz;    /* that position, zone metres */
} MinimapPose;

/* Draw during the 2D HUD pass (between d2_begin and d2_flush): flushes the d2 batch, may refresh the
 * offscreen texture, draws the disc, then queues pins and the frame into d2 again. */
void minimap_draw(const MinimapPose *p, int mode);
/* Drop the minimap's tile cache (call when leaving the 3D zone). */
void minimap_release(void);
const char *minimap_mode_label(int mode);   /* "Heading-up" / "North-up" / "Off" */
const char *minimap_mode_value(int mode);   /* config.ini value: "on" / "northup" / "off" */

/* ---- layout and zoom ---- */
#define MM_SCREEN_R      34.0f   /* disc radius in screen px (68 px across) */
#define MM_TEX           128     /* offscreen texture size, px */
#define MM_TEX_SCALE     1.3f    /* texture half-size = this x the visible radius when it was drawn */
#define MM_SLACK_MOVE    0.2f    /* redraw once the player is this x radius from the texture centre */
#define MM_SLACK_GROW    1.08f   /* ... or the radius grew / shrank past these factors */
#define MM_SLACK_SHRINK  0.85f   /* (move + grow must stay below MM_TEX_SCALE: 0.2 + 1.08 < 1.3) */
#define MM_RADIUS_WALK   150.0f  /* visible radius on foot, metres */
#define MM_RADIUS_MAX    420.0f  /* fastest car */
#define MM_WALK_SPEED    4.0f    /* m/s: zoom starts widening above this (sprint, bike, car) */
#define MM_RADIUS_PER_MS 10.0f   /* extra metres of radius per m/s above MM_WALK_SPEED */

/* ---- maths (minimap_math.c, no globals) ---- */
/* World offset from the player (dx east, dz south, metres) -> screen offset from the disc centre (px,
 * y down) for a map rotated so that heading rot_deg points up (0 = north-up); ppm = px per metre. */
void  mm_to_screen(float dx, float dz, float rot_deg, float ppm, float *sx, float *sy);
void  mm_from_screen(float sx, float sy, float rot_deg, float ppm, float *dx, float *dz);
/* Clamp a screen offset to the circle of radius r. Returns 1 if it was outside (clamped). *ang_deg is
 * the direction of the point on screen, clockwise from up, 0..360 (the edge-arrow angle). */
int   mm_edge_clamp(float sx, float sy, float r, float *ex, float *ey, float *ang_deg);
/* Target visible radius for a ground speed (m/s); smoothing: exponential approach at `rate` per second. */
float mm_radius_for_speed(float speed);
float mm_smooth(float cur, float target, float rate, float dt);
/* The rendered texture: centre (zone metres), half-size and the radius it was drawn for. */
typedef struct { int valid; float cx, cz, half_m, radius_m; } MmTexView;
int   mm_needs_refresh(const MmTexView *t, float px, float pz, float radius_m);
void  mm_uv(const MmTexView *t, float wx, float wz, float *u, float *v);   /* (0,0) = north-west corner */
/* 2D map zoom level whose scale equals px_per_m at latitude lat_deg (256 px tiles, Web Mercator). */
float mm_equiv_zoom(float px_per_m, double lat_deg);
#endif
