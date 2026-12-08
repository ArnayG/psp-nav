#include "../loader.h"
#include <pthread.h>
#include <time.h>

enum { QUEUE_SIZE = 8, JOB_PENDING = 1, JOB_DONE = 2 };
static LoaderJob *queue[QUEUE_SIZE];
static unsigned read_pos, write_pos;
static int started, stopping;
static pthread_t thread;

static void idle(void) {
    const struct timespec delay = {0, 1000000};
    nanosleep(&delay, NULL);
}

static void *worker_main(void *unused) {
    (void)unused;
    for (;;) {
        unsigned read = __atomic_load_n(&read_pos, __ATOMIC_RELAXED);
        if (read == __atomic_load_n(&write_pos, __ATOMIC_ACQUIRE)) {
            if (__atomic_load_n(&stopping, __ATOMIC_ACQUIRE)) return NULL;
            idle();
            continue;
        }
        LoaderJob *job = queue[read % QUEUE_SIZE];
        job->run(job->arg);
        __atomic_store_n(&job->state, JOB_DONE, __ATOMIC_RELEASE);
        __atomic_store_n(&read_pos, read + 1, __ATOMIC_RELEASE);
    }
}

void loader_start(void) {
    if (started) return;
    stopping = 0;
    started = pthread_create(&thread, NULL, worker_main, NULL) == 0;
}

void loader_stop(void) {
    if (!started) return;
    __atomic_store_n(&stopping, 1, __ATOMIC_RELEASE);
    pthread_join(thread, NULL);
    started = 0;
}

int loader_submit(LoaderJob *job, void (*run)(void *), void *arg) {
    if (!started) {
        run(arg);
        return 0;
    }
    unsigned write = __atomic_load_n(&write_pos, __ATOMIC_RELAXED);
    if (__atomic_load_n(&job->state, __ATOMIC_ACQUIRE) == JOB_PENDING ||
        write - __atomic_load_n(&read_pos, __ATOMIC_ACQUIRE) >= QUEUE_SIZE) return -1;
    job->run = run;
    job->arg = arg;
    __atomic_store_n(&job->state, JOB_PENDING, __ATOMIC_RELAXED);
    queue[write % QUEUE_SIZE] = job;
    __atomic_store_n(&write_pos, write + 1, __ATOMIC_RELEASE);
    return 0;
}

int loader_collect(LoaderJob *job, int wait) {
    while (__atomic_load_n(&job->state, __ATOMIC_ACQUIRE) == JOB_PENDING) {
        if (!wait) return 0;
        idle();
    }
    return 1;
}
