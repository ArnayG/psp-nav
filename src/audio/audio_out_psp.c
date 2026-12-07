#define PN_AUDIO_OUT_IMPLEMENTATION
#include "audio_out.h"
#include "../platform/psp/hw.h"

#include <pspaudio.h>
#include <pspthreadman.h>
#include <psputils.h>

static int audio_channel = -1;
static SceUID audio_thread = -1;
static int output_error, retry_count, wanted;
static double retry_at;
static unsigned render_peak_us;
static int16_t audio_buffers[2][AUDIO_FRAMES * AUDIO_CHANNELS] __attribute__((aligned(64)));

#define AUDIO_CHANNEL_NOT_INITIALIZED 0x80260001u
#define AUDIO_CHANNEL_NOT_RESERVED 0x80260008u

static int audio_thread_main(SceSize args, void *argp)
{
    (void)args;
    (void)argp;
    unsigned slot = 0;
    while (__atomic_load_n(&audio_active, __ATOMIC_ACQUIRE)) {
        int16_t *buffer = audio_buffers[slot];
        u64 start = sceKernelGetSystemTimeWide();
        audio_render(buffer, AUDIO_FRAMES, 0);
        unsigned elapsed = (unsigned)(sceKernelGetSystemTimeWide() - start);
        if (elapsed > render_peak_us) render_peak_us = elapsed;
        sceKernelDcacheWritebackRange(buffer, sizeof audio_buffers[slot]);
        if (!__atomic_load_n(&audio_active, __ATOMIC_ACQUIRE)) break;
        output_error = sceAudioOutputBlocking(audio_channel, PSP_AUDIO_VOLUME_MAX, buffer);
        if (output_error < 0) break;
        /* The submitted buffer can still be playing when the call returns. */
        slot ^= 1;
    }
    __atomic_store_n(&audio_active, 0, __ATOMIC_RELEASE);
    return 0;
}

static int start_channel(void)
{
    int channel = sceAudioChReserve(PSP_AUDIO_NEXT_CHANNEL, AUDIO_FRAMES, PSP_AUDIO_FORMAT_STEREO);
    if (channel < 0) { psp_hw_error("audio reserve", channel); return channel; }
    SceUID thread = sceKernelCreateThread("pn_audio", audio_thread_main, 0x12, 16 * 1024,
                                         PSP_THREAD_ATTR_USER, NULL);
    if (thread < 0) {
        psp_hw_error("audio thread create", thread);
        psp_hw_error("audio channel release", sceAudioChRelease(channel));
        return thread;
    }
    audio_channel = channel;
    output_error = 0;
    render_peak_us = 0;
    __atomic_store_n(&audio_active, 1, __ATOMIC_RELEASE);
    int result = sceKernelStartThread(thread, 0, NULL);
    if (result < 0) {
        __atomic_store_n(&audio_active, 0, __ATOMIC_RELEASE);
        psp_hw_error("audio thread start", result);
        sceKernelDeleteThread(thread);
        psp_hw_error("audio channel release", sceAudioChRelease(channel));
        audio_channel = -1;
        return result;
    }
    audio_thread = thread;
    plat_log("audio: channel %d, thread %08x", channel, (unsigned)thread);
    return 0;
}

static int stop_channel(void)
{
    if (audio_thread < 0) return 0;
    __atomic_store_n(&audio_active, 0, __ATOMIC_RELEASE);
    SceUInt timeout = 150000;
    int result = sceKernelWaitThreadEnd(audio_thread, &timeout);
    if (result < 0) {
        /* Retain the thread/channel and PCM ownership until the wait actually succeeds. */
        psp_hw_error("audio join", result);
        return result;
    }
    double until = plat_time() + 0.06;
    int remaining;
    while ((remaining = sceAudioGetChannelRestLen(audio_channel)) > 0 && plat_time() < until)
        sceKernelDelayThread(2000);
    if (remaining > 0) {
        psp_hw_error("audio playback drain timeout", -1);
        return -1;
    }
    result = sceAudioChRelease(audio_channel);
    psp_hw_error("audio channel release", result);
    if (result < 0 && (unsigned)result != AUDIO_CHANNEL_NOT_INITIALIZED &&
        (unsigned)result != AUDIO_CHANNEL_NOT_RESERVED) return result;
    psp_hw_error("audio output", output_error);
    plat_log("audio: render peak %u us, queue drops %u, stack free %d", render_peak_us,
             (unsigned)__atomic_load_n(&audio_stats.dropped_commands, __ATOMIC_RELAXED),
             sceKernelGetThreadStackFreeSize(audio_thread));
    psp_hw_error("audio thread delete", sceKernelDeleteThread(audio_thread));
    audio_thread = -1;
    audio_channel = -1;
    return 0;
}

int audio_out_start(int rate, int flags)
{
    (void)flags;   /* the launch policy only matters to the SDL backend */
    if (rate != SFX_RATE) return -1;
    if (wanted) return 0;
    if (audio_thread >= 0 && stop_channel() < 0) return -1;
    if (audio_prepare(rate) < 0) return -1;
    wanted = 1;
    retry_count = 0;
    retry_at = plat_time() + 1;
    return start_channel();
}

void audio_out_stop(void)
{
    wanted = 0;
    stop_channel();
}

void psp_audio_service(int suspended)
{
    if (suspended) {
        stop_channel();
        retry_count = 0;
        retry_at = 0;
        return;
    }
    if (!wanted || plat_time() < retry_at) return;
    if (audio_thread >= 0 && __atomic_load_n(&audio_active, __ATOMIC_ACQUIRE)) {
        if (plat_time() >= retry_at + 3) retry_count = 0;
        return;
    }
    if (retry_count >= 3) return;
    retry_count++;
    retry_at = plat_time() + 1;
    if (stop_channel() == 0) start_channel();
}
