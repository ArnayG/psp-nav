/* 2D vector map mode. */
#ifndef PN_MAP_H
#define PN_MAP_H
#include "../platform/plat.h"
#include "tilecache.h"

enum { MAP_NONE, MAP_TP, MAP_QUIT, MAP_TRAVEL };
#ifdef __PSP__
void map_psp_trim(void);
#endif

int  map_init(void);                     /* tile packs open on demand */
void map_shutdown(void);
void map_set_view(double lat, double lon, float zoom);
void map_set_arrival_view(double lat, double lon, float zoom);
void map_follow(int on);
/* Returns MAP_TP (TP into map_tp_zone()), MAP_QUIT or MAP_NONE. */
int  map_update(const Input *in, double dt);
int  map_tp_zone(void);
void map_view_center(double *lat, double *lon);
int  map_view_region(void);              /* region containing the view centre, else the nearest; -1 none */
void map_draw(void);
/* Tile loads share the map's open pak cache with the minimap. */
TileMesh *map_get_tile(TileCache *cache, int ri, int z, int x, int y, int *absent);
#endif
