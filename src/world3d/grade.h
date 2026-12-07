/* Load-time colour grade (docs/ART.md 2.2): warm highlights, cool shadows, a little more saturation and a
 * soft S-curve, applied once to each vertex colour when a chunk is decoded (integer maths, never per
 * frame). The preset is the zone's regional identity; the daylight engine tints per frame on top. */
#ifndef PN_GRADE_H
#define PN_GRADE_H
#include <stdint.h>

enum { GRADE_OFF, GRADE_CAMPUS, GRADE_CALIFORNIA, GRADE_MIDWEST, GRADE_FLORIDA, GRADE_COUNT };

/* Pick the preset from a zone's id / style / category (NULLs allowed). PN_GRADE=off|campus|california|
 * midwest|florida in the environment overrides it (desktop before/after captures). Returns the preset. */
int  grade_select(const char *zone_id, const char *style, const char *category);
void grade_set(int preset);
int  grade_get(void);
/* Grade one opaque ABGR colour (alpha kept). Identity when the preset is GRADE_OFF. */
uint32_t grade_abgr(uint32_t c);
#endif
