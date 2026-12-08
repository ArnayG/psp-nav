#ifndef PN_PSP_HW_H
#define PN_PSP_HW_H

#include "../plat.h"

typedef struct {
    int state;
    void (*run)(void *);
    void *arg;
} PspIoJob;

/* Jobs and their arguments stay live until completion has been collected. Main is the sole producer. */
int psp_io_start(void);
int psp_io_submit(PspIoJob *job, void (*run)(void *), void *arg);
int psp_io_collect(PspIoJob *job, int wait);
void psp_io_stop(void);
void psp_io_pause(int paused);
int psp_power_suspended(void);
int psp_file_busy(const PlatFile *f);
uint32_t psp_file_size(PlatFile *f);
/* Blocking read on the loader only. The job owns the file and a cache-line-aligned buffer. */
int psp_worker_read(PlatFile *f, uint32_t offset, void *dst, uint32_t size);
int psp_read_then(PlatFile *f, uint32_t offset, void *dst, uint32_t size,
                  void (*complete)(void *), void *arg);

void psp_boot_options(const char *argv0, int diagnostics);
int psp_service(void);  /* -1 suspended or exiting, 0 normal, 1 resumed */
int psp_diagnostics(const Input *in);
void psp_loading(const char *message);
void psp_loading_tick(void);
void psp_hw_error(const char *operation, int result);
void psp_memory_log(const char *stage);
int psp_low_memory(void);
void *psp_load_bounded(const char *path, size_t *size_out, size_t limit);
void psp_audio_service(int suspended);
void psp_gps_diagnostics(char *status, size_t size);

#endif
