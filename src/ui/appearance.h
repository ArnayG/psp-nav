/* START > Appearance: the outfit picker (docs/ART.md 4.3). A compact panel on the left; in 3D the camera
 * swings round to face the avatar while it is open. Changes apply live and are saved on close to
 * data/user/appearance.ini (gitignored). */
#ifndef PN_APPEARANCE_H
#define PN_APPEARANCE_H
#include "ui.h"

void appearance_open(void);
int  appearance_active(void);
/* Call first in the START-menu branch: returns 1 while the panel is open (it took the input). */
int  appearance_update(const Input *in);
void appearance_draw(void);
#endif
