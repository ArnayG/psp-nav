#ifndef PN_WR_BATCH_H
#define PN_WR_BATCH_H
#include "chunks.h"
#include <string.h>

#define WR_BATCH_WORDS ((WC_SLOTS * WC_CELLS + 31) / 32)

/* Material ID is the primary key, visible cell order the secondary key.
 * Clear a row only when that material first appears in the frame. */
typedef struct {
    uint64_t used;
    uint32_t cells[PN_MATERIALS][WR_BATCH_WORDS];
} WRBatch;

static inline uint64_t wr_material_bit(unsigned id) { return UINT64_C(1) << (id - 1); }

static inline void wr_batch_add(WRBatch *batch, unsigned id, unsigned cell, unsigned words) {
    uint32_t *row = batch->cells[id - 1];
    uint64_t bit = wr_material_bit(id);
    if (!(batch->used & bit)) {
        memset(row, 0, words * sizeof(*row));
        batch->used |= bit;
    }
    row[cell / 32] |= UINT32_C(1) << (cell % 32);
}

/* Pop the first cell in a nonempty word. */
static inline unsigned wr_batch_take(uint32_t *word) {
    unsigned cell = __builtin_ctz(*word);
    *word &= *word - 1;
    return cell;
}

static inline int wr_batch_merge(const WTexRun *first, uint32_t count, const WTexRun *next) {
    return first->material == next->material && first->first + count == next->first &&
           count + next->count <= R_DRAW_MAX_VERTICES;
}
#endif
