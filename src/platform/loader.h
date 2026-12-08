/* One render-thread producer. Job data stays owned by the worker until collect acquires completion. */
#ifndef PN_LOADER_H
#define PN_LOADER_H

#ifdef __PSP__
#include "psp/hw.h"
typedef PspIoJob LoaderJob;
#define loader_submit psp_io_submit
#define loader_collect psp_io_collect
#elif defined(PN_DESKTOP_LOADER)
typedef struct {
    int state;
    void (*run)(void *);
    void *arg;
} LoaderJob;

void loader_start(void);
void loader_stop(void);
int loader_submit(LoaderJob *job, void (*run)(void *), void *arg);
int loader_collect(LoaderJob *job, int wait);
#else
typedef struct { int unused; } LoaderJob;
static inline int loader_submit(LoaderJob *job, void (*run)(void *), void *arg) {
    (void)job;
    run(arg);
    return 0;
}
static inline int loader_collect(LoaderJob *job, int wait) {
    (void)job;
    (void)wait;
    return 1;
}
#endif

#endif
