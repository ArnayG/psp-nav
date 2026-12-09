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
    int minimap;            /* [ui] minimap = on (heading-up, 1) | northup (2) | off (0: the compass) */
    int lm_popups;          /* [ui] landmark_popups = all (0) | major (1) | off (2): LP_* in ui/landmark_popup.h */
    double fixed_lat, fixed_lon; /* [gps] fixed_lat/fixed_lon (optional) */
    Tunables tun;           /* [game] movement tunables (walk/bike/grapple), see data/config.ini */
    float near_dist;        /* [gfx] near_dist: chunks closer than this draw near detail (lod 1), metres */
    float far_dist;         /* [gfx] far_dist: 3D view/load distance, metres; 0 = zone fog_end + 20 */
    int adaptive;           /* [gfx] adaptive = 1: adjust 3D quality when frames run long */
    int time_of_day;        /* [gfx] time_of_day = auto|day|evening|night: CONFIG_TOD_* (= DaylightMode values) */
    int textures;           /* [gfx] textures = on | off */
    char texture_set[32];   /* [gfx] texture_set: filename stem under data/textures/ */
    int ambient;            /* [gfx] ambient = on | off: people, birds, flags, fountains (world3d/ambient.c) */
    int volume;             /* [audio] volume = 0..100 (percent) */
    int debug_perf;         /* [debug] perf = 1: profiler overlay on from the start */
    int show_unlisted;      /* [debug] show_unlisted_campuses = 1: load campuses not yet "listed" (agents' tests) */
} Config;

/* [gfx] time_of_day values, in the order of DaylightMode (src/world3d/daylight.h). */
enum { CONFIG_TOD_AUTO, CONFIG_TOD_DAY, CONFIG_TOD_EVENING, CONFIG_TOD_NIGHT, CONFIG_TOD_COUNT };
const char *config_tod_name(int tod);      /* "auto" | "day" | "evening" | "night" */
int  config_tod_parse(const char *s);      /* unknown -> CONFIG_TOD_AUTO */

void config_defaults(Config *c);
int  config_load(Config *c, const char *path);          /* 0 = ok, -1 missing (defaults kept) */
/* Set key in section and rewrite the file, keeping comments/other keys. 0 = ok. */
int  config_save_value(const char *path, const char *section, const char *key, const char *value);
#endif
