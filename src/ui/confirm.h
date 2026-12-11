/* A small yes/no question over the map or the campus ("You're in Stanford Campus. Travel back?"). */
#ifndef PN_CONFIRM_H
#define PN_CONFIRM_H
#include "../platform/plat.h"

/* title: bold first line; body: second line; yes / no: the button labels ("travel back", "stay").
 * tag comes back from confirm_update on CROSS. */
void confirm_open(const char *title, const char *body, const char *yes, const char *no, int tag);
int  confirm_active(void);
/* While open it takes the input: the tag on CROSS, -2 on CIRCLE / START (closed), -1 otherwise. */
int  confirm_update(const Input *in);
void confirm_draw(void);   /* inside a d2_begin/d2_flush pass; draws nothing once closed */
#endif
