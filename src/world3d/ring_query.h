#ifndef PN_RING_QUERY_H
#define PN_RING_QUERY_H
#include "phys.h"

#define RING_QUERY_MAX 384
#define RING_QUERY_BUCKETS 1024

typedef struct {
    struct {
        const PRing *ring;
        float distance2;
    } entries[RING_QUERY_MAX];
    unsigned short heap[RING_QUERY_MAX];
    unsigned short bucket[RING_QUERY_BUCKETS];  /* entry index plus one */
    struct {
        float inv_x, inv_z, clearance, min_top;
    } focus[2];
    int count, nfocus;
    float x, z, radius;
} RingQuery;

void ring_query_begin(RingQuery *q, float x, float z, float radius);
void ring_query_focus(RingQuery *q, float end_x, float end_z, float clearance, float min_top);
void ring_query_add(RingQuery *q, const PRing *ring);
int ring_query_result(const RingQuery *q, const PRing **out);
#endif
