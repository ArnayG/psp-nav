#include "hw.h"
#include <pspkernel.h>

enum { IO_QUEUE = 8, IO_PENDING = 1, IO_DONE = 2 };
static PspIoJob *queue[IO_QUEUE];
static unsigned read_pos, write_pos;
static int paused, stopping;
static SceUID worker = -1, wake = -1, completion = -1;

static int worker_main(SceSize args, void *argp)
{
    (void)args;
    (void)argp;
    for (;;) {
        if (sceKernelWaitSema(wake, 1, NULL) < 0) return -1;
        unsigned read = __atomic_load_n(&read_pos, __ATOMIC_RELAXED);
        if (read == __atomic_load_n(&write_pos, __ATOMIC_ACQUIRE)) return 0;
        PspIoJob *job = queue[read % IO_QUEUE];
        while (plat_running() && psp_power_suspended()) sceKernelDelayThread(10000);
        job->run(job->arg);
        __atomic_store_n(&job->state, IO_DONE, __ATOMIC_RELEASE);
        __atomic_store_n(&read_pos, read + 1, __ATOMIC_RELEASE);
        sceKernelSignalSema(completion, 1);
    }
}

int psp_io_start(void)
{
    wake = sceKernelCreateSema("pn_io_wake", 0, 0, IO_QUEUE + 1, NULL);
    if (wake < 0) return wake;
    completion = sceKernelCreateSema("pn_io_done", 0, 0, 1, NULL);
    worker = completion < 0 ? completion :
             sceKernelCreateThread("pn_io", worker_main, 0x24, 32 * 1024, PSP_THREAD_ATTR_USER, NULL);
    int result = worker < 0 ? worker : sceKernelStartThread(worker, 0, NULL);
    if (result < 0) {
        if (worker >= 0) sceKernelDeleteThread(worker);
        if (completion >= 0) sceKernelDeleteSema(completion);
        sceKernelDeleteSema(wake);
        worker = wake = completion = -1;
    }
    return result;
}

int psp_io_submit(PspIoJob *job, void (*run)(void *), void *arg)
{
    unsigned write = __atomic_load_n(&write_pos, __ATOMIC_RELAXED);
    if (worker < 0 || paused || stopping || __atomic_load_n(&job->state, __ATOMIC_ACQUIRE) == IO_PENDING ||
        write - __atomic_load_n(&read_pos, __ATOMIC_ACQUIRE) >= IO_QUEUE) return -1;
    job->run = run;
    job->arg = arg;
    __atomic_store_n(&job->state, IO_PENDING, __ATOMIC_RELAXED);
    queue[write % IO_QUEUE] = job;
    __atomic_store_n(&write_pos, write + 1, __ATOMIC_RELEASE);
    sceKernelSignalSema(wake, 1);
    return 0;
}

int psp_io_collect(PspIoJob *job, int wait)
{
    u64 start = sceKernelGetSystemTimeWide();
    while (__atomic_load_n(&job->state, __ATOMIC_ACQUIRE) == IO_PENDING) {
        if (!wait) return 0;
        if (plat_running() && psp_power_suspended()) start = sceKernelGetSystemTimeWide();
        unsigned limit = plat_running() ? 8000000 : 2000000;
        if (sceKernelGetSystemTimeWide() - start >= limit) {
            /* A wedged driver still owns the buffer. Exit as a process before callers free it. */
            psp_hw_error("I/O drain timeout", -1);
            sceKernelExitGame();
            sceKernelSleepThread();
        }
        SceUInt interval = 33000;
        sceKernelWaitSema(completion, 1, &interval);
        psp_loading_tick();
    }
    return 1;
}

void psp_io_pause(int value) { paused = value; }

void psp_io_stop(void)
{
    if (worker < 0) return;
    stopping = 1;
    sceKernelSignalSema(wake, 1);
    SceUInt timeout = 2000000;
    int result = sceKernelWaitThreadEnd(worker, &timeout);
    if (result < 0) {
        psp_hw_error("I/O worker join", result);
        return;
    }
    sceKernelDeleteThread(worker);
    sceKernelDeleteSema(wake);
    sceKernelDeleteSema(completion);
    worker = wake = completion = -1;
}
