/* 2D vector map mode. */
#ifndef PN_MAP_H
#define PN_MAP_H
#include "../platform/plat.h"
#include "../data/pak.h"

enum { MAP_NONE, MAP_TP, MAP_QUIT, MAP_TRAVEL };
int  map_init(void);                     /* opens region packs; errors go to g_app.error */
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
/* Region ri's tile pak (opened on demand, shared with the minimap so a region is opened once); NULL if bad. */
Pak *map_region_pak(int ri);
#endif
