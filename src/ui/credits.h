/* Zone data credits (zone.json "credits": {"toast": "...", "lines": ["...", ...]}, written by the builder from
 * tools/campuses/<id>.yaml): a 3.5 s toast on entering a campus and the START > About / Credits panel. */
#ifndef PN_CREDITS_H
#define PN_CREDITS_H
#include "../platform/plat.h"

#define CREDITS_LINES 10
#define CREDITS_LEN 256

/* Parse a zone.json text (modified in place). Returns the number of credit lines (0 = none / no key). */
int  credits_parse(char *json_text);
int  credits_load(const char *zone_json_path);   /* file wrapper; clears the previous zone's credits */
void credits_clear(void);                        /* no zone credits: the panel shows the base sources (2D map) */
const char *credits_toast(void);                 /* "" when the zone has none */
int  credits_count(void);
const char *credits_line(int i);

void credits_arrive(void);    /* queue the arrival toast (shown once the current toast, if any, ends) */
void credits_tick(void);      /* call every frame in the world */
void credits_open(void);
int  credits_is_open(void);
int  credits_update(const Input *in);   /* 1 while the panel is open (consumes input) */
void credits_draw(void);
#endif
