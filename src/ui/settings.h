/* The settings sections shared by the map and campus START menus (OptMenu, ui.h): DISPLAY (Time of day,
 * Units, Minimap, Landmark popups), GPS (Source), GAME (Camera, Appearance..., Volume). Each change applies at once and is
 * saved to config.ini. The menus add their own actions around these rows. */
#ifndef PN_SETTINGS_H
#define PN_SETTINGS_H
#include "ui.h"

enum { SET_TOD = 100, SET_UNITS, SET_MINIMAP, SET_GPS, SET_CAMERA, SET_VOLUME, SET_APPEARANCE, SET_LM_POPUPS };   /* SET_APPEARANCE opens the outfit picker (appearance.h) */

/* Append the sections. lat/lon = where "Auto" time of day is evaluated (the place in view);
 * camera_first = the camera value to show (campus: the live camera, map: [game] camera). */
void settings_add(OptMenu *m, double lat, double lon, int camera_first);
/* Apply a SET_* row change (dir = +1 / -1). camera_first points at the live camera flag to flip
 * (it is also stored as [game] camera). Returns 1 if id was a settings row. */
int  settings_apply(int id, int dir, int *camera_first);
#endif
