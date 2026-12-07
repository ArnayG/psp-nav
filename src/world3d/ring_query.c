#include "ring_query.h"
#include <math.h>
#include <stdint.h>
#include <string.h>

#define MASK (RING_QUERY_BUCKETS - 1)

static unsigned hash_ring(const PRing *ring) {
    uint32_t x = 0, z = 0, hash;
    if (ring->xz[0] != 0) memcpy(&x, &ring->xz[0], sizeof(x));
    if (ring->xz[1] != 0) memcpy(&z, &ring->xz[1], sizeof(z));
    hash = (x ^ (z * UINT32_C(0x9e3779b9))) + (unsigned)ring->n;
    hash ^= hash >> 16;
    hash *= UINT32_C(0x7feb352d);
    return (hash ^ (hash >> 15)) & MASK;
}

static unsigned find_bucket(const RingQuery *q, const PRing *ring) {
    unsigned b = hash_ring(ring);
    while (q->bucket[b]) {
        const PRing *old = q->entries[q->bucket[b] - 1].ring;
        if (old == ring || (old->n == ring->n && old->xz[0] == ring->xz[0] && old->xz[1] == ring->xz[1] &&
                            !memcmp(old->xz, ring->xz, (size_t)ring->n * 2 * sizeof(float)))) break;
        b = (b + 1) & MASK;
    }
    return b;
}

static void remove_bucket(RingQuery *q, const PRing *ring) {
    unsigned b = find_bucket(q, ring);
    q->bucket[b] = 0;
    /* Reinsert the remainder of the probe cluster so searches still reach each entry. */
    for (b = (b + 1) & MASK; q->bucket[b]; b = (b + 1) & MASK) {
        unsigned short entry = q->bucket[b];
        q->bucket[b] = 0;
        q->bucket[find_bucket(q, q->entries[entry - 1].ring)] = entry;
    }
}

void ring_query_begin(RingQuery *q, float x, float z, float radius) {
    memset(q->bucket, 0, sizeof(q->bucket));
    q->count = q->nfocus = 0;
    q->x = x; q->z = z; q->radius = radius;
}

void ring_query_focus(RingQuery *q, float end_x, float end_z, float clearance, float min_top) {
    float dx = end_x - q->x, dz = end_z - q->z;
    int i = q->nfocus;
    if ((!dx && !dz) || i >= 2) return;
    q->focus[i].inv_x = dx ? 1.0f / dx : 0;
    q->focus[i].inv_z = dz ? 1.0f / dz : 0;
    q->focus[i].clearance = clearance;
    q->focus[i].min_top = min_top;
    q->nfocus++;
}

static int clip_axis(float lo, float hi, float inv, float *enter, float *leave) {
    if (!inv) return lo <= 0 && hi >= 0;
    *enter = fmaxf(*enter, fminf(lo * inv, hi * inv));
    *leave = fminf(*leave, fmaxf(lo * inv, hi * inv));
    return *enter <= *leave;
}

void ring_query_add(RingQuery *q, const PRing *ring) {
    float dx = fmaxf(0, fmaxf(ring->x0 - q->x, q->x - ring->x1));
    float dz = fmaxf(0, fmaxf(ring->z0 - q->z, q->z - ring->z1));
    float distance2 = dx * dx + dz * dz;
    unsigned b;
    int i, index;
    if (dx > q->radius || dz > q->radius) return;
    for (i = 0; i < q->nfocus && distance2 > 4.0f; i++) {
        float pad = q->focus[i].clearance, enter = 0, leave = 1;
        if (ring->has_top && ring->top < q->focus[i].min_top) continue;
        if (clip_axis(ring->x0 - q->x - pad, ring->x1 - q->x + pad, q->focus[i].inv_x, &enter, &leave) &&
            clip_axis(ring->z0 - q->z - pad, ring->z1 - q->z + pad, q->focus[i].inv_z, &enter, &leave)) {
            /* Keep immediate obstacles first, then retain rings along the swept queries. */
            distance2 = 4.0f + distance2 * 0.001f;
            break;
        }
    }
    b = find_bucket(q, ring);
    if (q->bucket[b]) {
        i = q->bucket[b] - 1;
        if (ring->has_top && !q->entries[i].ring->has_top) q->entries[i].ring = ring;
        return;
    }
    if (q->count < RING_QUERY_MAX) {
        index = i = q->count++;
        /* Sift up in a max heap, with the farthest retained ring at the root. */
        while (i > 0) {
            int parent = (i - 1) / 2;
            if (q->entries[q->heap[parent]].distance2 >= distance2) break;
            q->heap[i] = q->heap[parent];
            i = parent;
        }
    } else {
        index = q->heap[0];
        if (distance2 >= q->entries[index].distance2) return;
        remove_bucket(q, q->entries[index].ring);
        b = find_bucket(q, ring);
        for (i = 0; i * 2 + 1 < q->count;) {
            int child = i * 2 + 1;
            if (child + 1 < q->count && q->entries[q->heap[child + 1]].distance2 > q->entries[q->heap[child]].distance2)
                child++;
            if (q->entries[q->heap[child]].distance2 <= distance2) break;
            q->heap[i] = q->heap[child];
            i = child;
        }
    }
    q->heap[i] = (unsigned short)index;
    q->entries[index].ring = ring;
    q->entries[index].distance2 = distance2;
    q->bucket[b] = (unsigned short)(index + 1);
}

int ring_query_result(const RingQuery *q, const PRing **out) {
    int i;
    for (i = 0; i < q->count; i++) out[i] = q->entries[i].ring;
    return q->count;
}
