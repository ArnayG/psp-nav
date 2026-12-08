#ifndef PN_PSP_DRAW_ACCOUNT_H
#define PN_PSP_DRAW_ACCOUNT_H

/* A span that fits is submitted in full. Count vertices by their actual byte stride. */
static inline int psp_account_draw(int fits, int count, int stride, unsigned submitted[4], unsigned *drops) {
    int bucket = stride == 8 ? 0 : stride == 12 ? 1 : stride == 16 ? 2 : 3;
    if (!fits) {
        (*drops)++;
        return 0;
    }
    submitted[bucket] += count;
    return count;
}

#endif
