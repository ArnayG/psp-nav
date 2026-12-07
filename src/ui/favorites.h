/* Favourites (★) for the travel picker and the landmark list.
 *
 * A favourite is keyed by a string: the destination id for places you can fly to (a university id such
 * as "stanford", or a zone id), and for landmarks the id of what they stand for (a university marker uses
 * its university id, a home landmark the id of the home zone it sits in), else "lm:<name>". So starring
 * Stanford in the picker also stars it in the landmark list.
 *
 * Defaults are computed, never stored in public files: Stanford and every home start favourited. Only
 * the user's own choices (including un-starring a default) are saved, to the gitignored
 * data/user/favorites.json:  { "format": 1, "favorites": { "<key>": true | false, ... } } */
#ifndef PN_FAVORITES_H
#define PN_FAVORITES_H

#define FAV_MAX 256           /* stored choices; more are ignored on load */
#define FAV_KEY 48
#define FAV_FILE "user/favorites.json"   /* under the data dir (app_path) */
#define FAV_DIR "user"

void fav_reset(void);                       /* forget every stored choice (defaults remain) */
int  fav_load(const char *path);            /* 0 ok, -1 missing/unreadable (choices cleared either way) */
int  fav_save(const char *path, const char *dir);  /* writes the choices; creates dir first. 0 = ok */
/* Effective state: the stored choice for key, else def. */
int  fav_get(const char *key, int def);
/* Flip the effective state and store it as a choice; returns the new state. */
int  fav_toggle(const char *key, int def);
int  fav_count(void);                       /* stored choices */

/* Default favourites (computed): Stanford and homes. */
#define FAV_DEFAULT_ID "stanford"
/* Landmark key for g_app.lm[li] (see above); out must hold FAV_KEY bytes. */
void fav_lm_key(int li, char *out, int n);
int  fav_lm_default(int li);                /* home landmark or the Stanford university marker */
int  fav_lm(int li);                        /* effective state of landmark li */

/* Convenience: toggle + save to data/user/favorites.json (a toast only if saving fails). Returns the new state. */
int  fav_toggle_save(const char *key, int def, const char *name);
#endif
