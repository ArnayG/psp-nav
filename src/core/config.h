/* data/config.ini (keys in docs/FORMATS.md). */
#ifndef PN_CONFIG_H
#define PN_CONFIG_H
#include "../world3d/phys.h"   /* Tunables */

typedef struct {
    char gps_backend[16];   /* usb | sim | fixed */
    char sim_gpx[128];      /* "auto" = data/sim/<zone>.gpx for the zone/region in view, else a file */
    double sim_start;       /* [gps] sim_start: seconds into the sim route at start (testing) */
    float smoothing;        /* 0..1, higher = smoother */
    int metric;             /* units */
    float start_zoom;
    float walk_speed, sprint_speed;
    int camera_first;       /* camera = first */
    double fixed_lat, fixed_lon; /* [gps] fixed_lat/fixed_lon (optional) */
    Tunables tun;           /* [game] movement tunables (walk/bike/grapple), see data/config.ini */
    float near_dist;        /* [gfx] near_dist: chunks closer than this draw near detail (lod 1), metres */
    float far_dist;         /* [gfx] far_dist: 3D view/load distance, metres; 0 = zone fog_end + 20 */
    int adaptive;           /* [gfx] adaptive = 1: shrink near/far distances when frames run long */
    int debug_perf;         /* [debug] perf = 1: profiler overlay on from the start */
} Config;

void config_defaults(Config *c);
int  config_load(Config *c, const char *path);          /* 0 = ok, -1 missing (defaults kept) */
/* Set key in section and rewrite the file, keeping comments/other keys. 0 = ok. */
int  config_save_value(const char *path, const char *section, const char *key, const char *value);
#endif
