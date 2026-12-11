/* Shared application state (one global App), landmarks, zone/region metadata. */
#ifndef PN_APP_H
#define PN_APP_H
#include "platform/plat.h"
#include "core/config.h"
#include "core/geo.h"
#include "core/smooth.h"
#include "gps/gps.h"
#include "data/model.h"

/* public landmarks.json + the zone sets in data/landmarks/ (Stanford ~94) + universities + private homes */
#define MAX_LANDMARKS 384
/* Zone/region METADATA slots (zone.json / region.json fields only): zone assets load lazily (only the
 * active zone's chunks + heightfield are resident) and region tile paks open on demand (map.c), so
 * these only size the info arrays (~7 KB a zone): the shipped catalogue plus a personal overlay of homes fit, which
 * tools/tests/test_universities.py checks; a row past a limit is logged and toasted (app_slots_dropped). */
#define MAX_ZONES 112
#define MAX_REGIONS 112
#define MAX_POLY 256
#define MAX_UNIS 96
#define MAX_ZONE_VEHICLES 32

enum { ICON_PIN, ICON_STAR, ICON_FOOD, ICON_BOOK, ICON_FLAG, ICON_HOME, ICON_HEART, ICON_UNI,
       ICON_DORM, ICON_TREE, ICON_ART };

/* Where an entry came from. Only LM_USER entries are written back to data/landmarks.json. */
enum { LM_USER, LM_PRIVATE, LM_UNI, LM_ZONE };   /* LM_ZONE: data/landmarks/<zone>.json (generated) */
/* List/picker groups (docs/FORMATS.md "Categories"): Homes, Universities, then everything else. */
enum { CAT_HOME, CAT_UNI, CAT_OTHER, CAT_COUNT };

typedef struct {
    char name[48], category[24], note[64], where[32];
    double lat, lon;
    int icon, show3d;
    int src;                 /* LM_* */
    uint32_t color;          /* ABGR */
    uint32_t color2;         /* second school colour (universities), else 0 */
    char abbr[12];           /* short map label (universities) */
    /* tiered landmark sets (docs/FORMATS.md "data/landmarks/<zone>.json"); 0 / "" when absent */
    char shortname[20];      /* what students call it ("MemChu", "FloMo"); "" = name */
    char blurb[96];          /* one-line context for the proximity popup */
    int tier;                /* 1 major (always popped, always on the map), 2 popup, 3 pin only; 0 = untiered */
    float radius;            /* popup trigger radius in metres (0 = untiered: no popup, except homes) */
    int zid;                 /* zone index + 1 of the zone set (LM_ZONE) it came from; 0 = not campus-bound */
} Landmark;
#define LM_MERGE_M 250.0     /* a zone-set entry merges into your same-named pin only within this distance */
/* 1 if (lat, lon) is a usable position (both finite, |lat| <= 90, |lon| <= 180) */
int app_latlon_ok(double lat, double lon);

/* data/universities.json (docs/FORMATS.md); each one also appears in g_app.lm as a LM_UNI landmark. */
typedef struct {
    char id[24], name[48], where[32], abbr[12], airport[8], zone_id[32], region_id[32];
    double lat, lon;
    int has_airport_ll;
    double airport_lat, airport_lon;
    uint32_t color, color2;
    int zone, region, lm;    /* indices (-1 none) */
} University;

typedef struct {
    char id[32], name[48], dir[160];
    double origin_lat, origin_lon;
    float y_ref_m;
    float terrain_mesh_m;       /* drawn terrain grid (0 = twice the heightfield cell, the pipeline default) */
    float paint_lift_m;         /* ground paint (roads, lawns, walks) sits this far above the terrain mesh */
    double poly[MAX_POLY * 2];  /* lat,lon interleaved */
    int npoly;
    int chunk_size, chunk_range[4];
    char pak[64], height[64];
    uint32_t sky, fog;
    float fog_start, fog_end;
    float spawn[3];
    VehiclePlacement vehicles[MAX_ZONE_VEHICLES];
    int nvehicles;
    GeoZone geo;
    char style[24], region_id[32], airport[8];   /* optional zone.json keys */
    char category[12], where[32];                /* "campus" (default) | "university" | "home"; e.g. "Indiana" */
    int has_airport_ll;                          /* zone.json "airport_ll" */
    double airport_lat, airport_lon;
    int priv;                                    /* listed in data/private/manifest.json (files under private/) */
    int travel_only;                             /* explicit travel destination with no GPS entry */
    int has_home;
    double home_lat, home_lon;  /* travel arrival point (zone.json "home") */
    int region;                 /* index into g_app.regions, -1 none ("region" key, else bbox of origin) */
} ZoneInfo;

typedef struct {
    char id[32], name[48], dir[160], pak[64], attribution[96];
    double tile_bounds[4];  /* west, north, east, south in zoom-zero tile coordinates */
    int priv;
    double bbox[4];
    int data_zooms[8], ndz;
    float min_zoom, max_zoom;
} RegionInfo;

enum { MODE_MAP, MODE_CAMPUS, MODE_TRAVEL };

typedef struct {
    char data_dir[208];
    char config_path[224];
    Config cfg;
    int mode;
    RegionInfo regions[MAX_REGIONS]; int nregions;
    ZoneInfo zones[MAX_ZONES]; int nzones;
    Landmark lm[MAX_LANDMARKS]; int nlm;
    University uni[MAX_UNIS]; int nuni;
    int target;              /* go-to landmark index, -1 none */
    GpsFix raw;
    SmoothFix fix;
    int fix_fresh;           /* fix.valid is the last known position; this says a sample arrived recently */
    GpsOpts gps_opts;
    char sim_path[288];      /* current sim route file (gps_opts.sim_gpx points here) */
    int sim_zone;            /* zone whose route the sim replays (-1 = a fixed file / none) */
    int sim_auto;            /* config sim_gpx = auto: follow the zone/region in view */
    double fade_until;       /* fade-in from black after travel */
    char error[160];         /* persistent on-screen error (e.g. data missing) */
    char toast[128]; double toast_until;
    double now, dt;
    int quit;
} App;

extern App g_app;

/* path helper: data_dir + rel, in a rotating static buffer */
const char *app_path(const char *rel);
void app_toast(const char *msg);
/* Catalogue rows (zones, regions, universities, landmarks) the last app_load_data had no MAX_* slot for: each is
 * logged and the count is toasted; tests assert 0 on the shipped data (tools/tests/test_universities.py). */
int app_slots_dropped(void);
int  app_load_data(void);              /* manifest, regions, zones, landmarks; sets g_app.error */
/* 1 = load campuses whose universities.json row says "listed": false ([debug] show_unlisted_campuses = 1 or
 * PN_SHOW_UNLISTED=1; test harnesses only). Off by default: unlisted campuses are dropped at load. */
int  app_show_unlisted(void);
/* data/landmarks.json, then data/private/landmarks.json, then the universities (data/universities.json). */
int  app_load_landmarks(void);
int  app_save_landmarks(void);         /* writes only the LM_USER entries to data/landmarks.json */
int  app_lm_group(const Landmark *l);  /* CAT_* of a landmark */
/* Landmark category group for the list and popups (LMC_*); legacy categories map in (park -> outdoors ...). */
enum { LMC_LANDMARK, LMC_DORM, LMC_DINING, LMC_ATHLETICS, LMC_ACADEMIC, LMC_OUTDOORS, LMC_ART, LMC_OTHER, LMC_COUNT };
int  app_lm_cat(const Landmark *l);
const char *app_lm_cat_label(int lmc);   /* "Landmark", "Dorm", "Dining" ... */
int  app_zone_group(int zi);           /* CAT_* of a zone (zone.json "category") */
/* Airport of a zone: zone.json airport_ll, else the built-in table by code. 0 if unknown. */
int  app_zone_airport(int zi, double *lat, double *lon);
int  app_zone_at(double lat, double lon); /* index of zone whose polygon contains the point, -1 none */
int  app_zone_by_id(const char *id);      /* -1 if unknown */
/* Zone holding your real position (the GPS / manual fix), -1 outside every zone or without a fix. Cached:
 * the polygons are only tested again once the fix moved ~2 m (or the zone list changed). */
int  app_real_zone(void);
/* Nearest zone you can stand in (not travel_only) to a point: 0 m inside it, else the distance to its outline
 * (to its origin past 100 km). -1 without zones. */
int  app_zone_nearest(double lat, double lon, double *dist_m);
int  app_region_by_id(const char *id);    /* -1 if unknown */
int  app_region_at(double lat, double lon);   /* smallest region bbox containing the point, -1 none */
int  app_region_near(double lat, double lon); /* containing region, else the nearest one, -1 if no regions */
int  app_zone_in_region(int region);       /* first zone in that region, -1 none */
/* Point a zone's travel arrival / map centre lands on: home, else default_spawn, else origin. */
int   app_zone_arrival(int zi, float spawn[3], double *lat, double *lon); /* returns whether to face the house */
void app_zone_home(int zi, double *lat, double *lon);
/* "zone, region" for the HUD; the name once when they match (zone "Springfield, IL" in region "Springfield, IL"),
 * either alone when the other index is < 0. Returns out. */
char *app_place_name(char *out, int n, int zi, int ri);
/* Sim GPS route: switch to data/sim/<zone>.gpx (data/private/sim/ for a private zone; if it exists) when the sim is in auto mode. restart = also
 * restart a running sim backend. Returns 1 if the route changed. */
int  app_sim_select_zone(int zi, int restart);
void app_format_dist(double m, char *buf, int n);  /* "350 ft", "1.2 mi", "80 m", "2.4 km" */
int  app_switch_gps(int backend);      /* restart GPS with a new backend + save to config.ini */
uint32_t app_parse_color(const char *hex, uint32_t def);
#endif
