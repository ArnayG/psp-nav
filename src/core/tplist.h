/* Recent teleports: the last TP_RECENT_MAX map teleports, newest first, kept in the gitignored
 * data/user/teleports.json ({ "format": 1, "recent": [ { "name": ..., "lat": ..., "lon": ... } ] }).
 * A teleport within TP_SAME_M of an earlier one moves that entry to the front instead of adding a row. */
#ifndef PN_TPLIST_H
#define PN_TPLIST_H
#define TP_RECENT_MAX 5
#define TP_SAME_M 15.0
#define TP_FILE "user/teleports.json"   /* under the data dir (app_path) */
#define TP_DIR "user"

typedef struct { char name[28]; double lat, lon; } TpSpot;
typedef struct { TpSpot s[TP_RECENT_MAX]; int n; } TpList;

void tpl_push(TpList *l, const char *name, double lat, double lon);
int  tpl_load(TpList *l, const char *path);   /* 0 ok, -1 missing / unreadable (list emptied either way) */
int  tpl_save(const TpList *l, const char *path, const char *dir);
#endif
