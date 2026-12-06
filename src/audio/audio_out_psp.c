#define PN_AUDIO_OUT_IMPLEMENTATION
#include "audio_out.h"

#include <pspaudio.h>
#include <pspthreadman.h>
#include <psputils.h>

static int audio_channel = -1;
static SceUID audio_thread = -1;
static int16_t audio_buffers[2][AUDIO_FRAMES * AUDIO_CHANNELS] __attribute__((aligned(64)));

static int audio_thread_main(SceSize args, void *argp)
{
    (void)args;
    (void)argp;
    unsigned slot = 0;
    while (__atomic_load_n(&audio_active, __ATOMIC_ACQUIRE)) {
        int16_t *buffer = audio_buffers[slot];
        audio_render(buffer, AUDIO_FRAMES, 0);
        sceKernelDcacheWritebackRange(buffer, sizeof audio_buffers[slot]);
        if (sceAudioOutputBlocking(audio_channel, PSP_AUDIO_VOLUME_MAX, buffer) < 0) break;
        /* The submitted buffer can still be playing when the call returns. */
        slot ^= 1;
    }
    __atomic_store_n(&audio_active, 0, __ATOMIC_RELEASE);
    return 0;
}

int audio_out_start(int rate)
{
    if (rate != SFX_RATE) return -1;
    if (audio_thread >= 0) {
        if (__atomic_load_n(&audio_active, __ATOMIC_ACQUIRE)) return 0;
        audio_out_stop();
    }
    if (audio_prepare(rate) < 0) return -1;

    int channel = sceAudioChReserve(PSP_AUDIO_NEXT_CHANNEL, AUDIO_FRAMES, PSP_AUDIO_FORMAT_STEREO);
    if (channel < 0) return channel;

    SceUID thread = sceKernelCreateThread("pn_audio", audio_thread_main, 0x12, 16 * 1024,
                                         PSP_THREAD_ATTR_USER, NULL);
    if (thread < 0) {
        sceAudioChRelease(channel);
        return thread;
    }

    audio_channel = channel;
    __atomic_store_n(&audio_active, 1, __ATOMIC_RELEASE);
    int result = sceKernelStartThread(thread, 0, NULL);
    if (result < 0) {
        __atomic_store_n(&audio_active, 0, __ATOMIC_RELEASE);
        sceKernelDeleteThread(thread);
        sceAudioChRelease(channel);
        audio_channel = -1;
        return result;
    }

    audio_thread = thread;
    return 0;
}

void audio_out_stop(void)
{
    if (audio_thread < 0) return;
    __atomic_store_n(&audio_active, 0, __ATOMIC_RELEASE);
    sceKernelWaitThreadEnd(audio_thread, NULL);
    sceAudioChRelease(audio_channel);
    sceKernelDeleteThread(audio_thread);
    audio_thread = -1;
    audio_channel = -1;
}
