/* Dev tool: dump posed avatar triangles for tools/avatar/preview_avatar.py (no GPU needed).
 *   cc -std=c99 -O1 -o build/dump_avatar tools/avatar/dump_avatar.c src/world3d/avatar.c tests/plat_stub.c -lm
 *   build/dump_avatar OUT.tri POSE PHASE TIME [speed sprint ground vy emote emote_t look...]
 * POSE: walk ride hang fall. The file holds: count, then per vertex "x y z abgr". */
#include "../../src/world3d/avatar.h"
#include "../../src/app.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

App g_app;
const char *app_path(const char *rel) { return rel; }

int main(int argc, char **argv) {
    AvatarState st;
    AvatarLook lk = *avatar_look();
    const Vertex *v;
    int n = 0, i, pose = AV_WALK, emote = 0;
    float phase, t, emote_t = 0, step;
    FILE *f;
    if (argc < 5) { fprintf(stderr, "usage: %s OUT POSE PHASE TIME [speed sprint ground vy emote emote_t look9]\n", argv[0]); return 2; }
    memset(&st, 0, sizeof(st));
    st.on_ground = 1;
    st.walk_speed = 1.6f; st.sprint_speed = 5.5f;
    if (!strcmp(argv[2], "ride")) pose = AV_RIDE;
    else if (!strcmp(argv[2], "hang")) pose = AV_HANG;
    else if (!strcmp(argv[2], "fall")) pose = AV_FALL;
    phase = (float)atof(argv[3]);
    t = (float)atof(argv[4]);
    if (argc > 5) st.speed = (float)atof(argv[5]);
    if (argc > 6) st.sprint = atoi(argv[6]);
    if (argc > 7) st.on_ground = atoi(argv[7]);
    if (argc > 8) st.vy = (float)atof(argv[8]);
    if (argc > 9) emote = atoi(argv[9]);
    if (argc > 10) emote_t = (float)atof(argv[10]);
    if (argc > 11 + AVL_FIELDS - 1) { for (i = 0; i < AVL_FIELDS; i++) lk.v[i] = (unsigned char)atoi(argv[11 + i]); avatar_look_set(&lk); }
    if (pose == AV_HANG && argc > 11 + AVL_FIELDS) { st.reach = 1; sscanf(argv[11 + AVL_FIELDS], "%f,%f,%f", &st.anchor[0], &st.anchor[1], &st.anchor[2]); }
    avatar_state(&st);
    /* run the clock up to TIME in 30 Hz steps so idle timers advance; start the emote at TIME - emote_t */
    for (step = 0; step <= t; step += 1.0f / 30) {
        g_app.now = step;
        if (emote && step >= t - emote_t && !avatar_emote_active() && step < t - emote_t + 0.05f) avatar_emote(emote);
        v = avatar_pose_mesh(pose, phase, &n);
    }
    g_app.now = t;
    v = avatar_pose_mesh(pose, phase, &n);
    f = fopen(argv[1], "w");
    if (!f) return 1;
    fprintf(f, "%d\n", n);
    for (i = 0; i < n; i++) fprintf(f, "%.4f %.4f %.4f %u\n", v[i].x, v[i].y, v[i].z, v[i].abgr);
    fclose(f);
    if (pose == AV_RIDE) {
        v = bike_mesh(&n);
        f = fopen(argv[1], "a");
        for (i = 0; i < n; i++) fprintf(f, "%.4f %.4f %.4f %u\n", v[i].x, v[i].y, v[i].z, v[i].abgr);
        fclose(f);
    }
    return 0;
}
