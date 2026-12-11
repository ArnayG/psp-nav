/* 2D vector map mode. */
#ifndef PN_MAP_H
#define PN_MAP_H
#include "../platform/plat.h"
#include "tilecache.h"
#include "../core/presence.h"

/* MAP_BACK3D: CIRCLE / START > Back to 3D view (main.c restores the saved spot, map_set_spot). */
enum { MAP_NONE, MAP_TP, MAP_QUIT, MAP_TRAVEL, MAP_BACK3D };
#ifdef __PSP__
void map_psp_trim(void);
#endif

int  map_init(void);                     /* tile packs open on demand */
void map_shutdown(void);
void map_set_view(double lat, double lon, float zoom);
void map_set_arrival_view(double lat, double lon, float zoom);
void map_follow(int on);
/* Returns MAP_TP (TP into map_tp_zone()), MAP_BACK3D, MAP_TRAVEL, MAP_QUIT or MAP_NONE. */
int  map_update(const Input *in, double dt);
int  map_tp_zone(void);
/* What the TP does (core/presence.h): TP_REAL = 3D at your real position (LIVE); TP_VIEW = teleport to exactly
 * the crosshair (map_view_center) in map_tp_zone(), free roam; TP_OUTSIDE = the crosshair is on no 3D zone. */
int  map_tp_kind(void);
/* What the crosshair is on (nearest landmark or map label), "" when nothing is near it. */
const char *map_under_name(void);
void map_spot_name(char *out, int n);   /* under the crosshair, "Near <x>", its zone, else "Map spot" */
void map_tp_name(char *out, int n);     /* MAP_TP's name: a re-used recent keeps its own, else map_spot_name */
/* Put the crosshair on a point (VIEWING): recent teleports, --map-goto automation. */
void map_goto(double lat, double lon);
/* Remember a teleport for START > Recent teleports (data/user/teleports.json, last 5). */
void map_recent_push(const char *name, double lat, double lon);
/* The 3D spot you came from: its marker on the map, CIRCLE goes back to it. NULL / have = 0 clears it. */
void map_set_spot(const ViewSpot *s);
/* "Return to my real location" on the map: follow the fix again, with a labelled pan. */
void map_return_real(void);
void map_view_center(double *lat, double *lon);
int  map_view_region(void);              /* region containing the view centre, else the nearest; -1 none */
void map_draw(void);
/* Tile loads share the map's open pak cache with the minimap. */
TileMesh *map_get_tile(TileCache *cache, int ri, int z, int x, int y, int *absent);
#endif
