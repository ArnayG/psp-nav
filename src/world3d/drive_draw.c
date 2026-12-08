/* Drivable cars: 3D drawing and the driving HUD (speed streaks, DRIVE badge, get-in prompt). */
#include "drive.h"
#include "../ui/draw2d.h"
#include "../ui/palette.h"
#include "../ui/ui.h"
#include <math.h>
#include <stdio.h>
#include <string.h>

#define NEAR_LOD_M 32.0f

/* Skid marks, near-plane safe: a quad with any corner close to / behind the near plane is skipped. */
static void draw_skids(const float planes[6][4]) {
    static Vertex v[DRIVE_SKIDS * 6];
    const float (*q)[12];
    int first, n = drive_skids(&q, &first), i, k, nv = 0;
    for (i = 0; i < n; i++) {
        const float *s = q[(first + i) % DRIVE_SKIDS];
        int ok = 1;
        uint32_t c = RGBA(38, 36, 34, 255);
        static const int idx[6] = {0, 1, 2, 0, 2, 3};
        for (k = 0; k < 4 && ok; k++)
            ok = planes[4][0] * s[3 * k] + planes[4][1] * s[3 * k + 1] + planes[4][2] * s[3 * k + 2] + planes[4][3] > 0.6f;
        if (!ok) continue;
        for (k = 0; k < 6; k++) {
            v[nv].abgr = c;
            v[nv].x = s[3 * idx[k]]; v[nv].y = s[3 * idx[k] + 1]; v[nv].z = s[3 * idx[k] + 2];
            nv++;
        }
    }
    if (nv) r_draw_tris(v, nv, 0);
}

/* The driver door while it is open: a dark opening over the painted door, and a body-coloured slab
 * (outer skin, darker trim inside, a glass pane with a painted frame) swung out about the hinge at its
 * front edge. The world pass draws with culling off, so each face is one quad. ~22 triangles. */
#define DOOR_MAX_DEG 64.0f
static int quad(Vertex *v, const float a[3], const float b[3], const float c[3], const float d[3], uint32_t col) {
    const float *p[6] = {a, b, c, a, c, d};
    int k;
    for (k = 0; k < 6; k++) { v[k].abgr = col; v[k].x = p[k][0]; v[k].y = p[k][1]; v[k].z = p[k][2]; }
    return 6;
}
static uint32_t shade(uint32_t c, float k) {
    unsigned r = (unsigned)((c & 0xff) * k), g = (unsigned)(((c >> 8) & 0xff) * k), b = (unsigned)(((c >> 16) & 0xff) * k);
    return 0xff000000u | (b > 255 ? 255 : b) << 16 | (g > 255 ? 255 : g) << 8 | (r > 255 ? 255 : r);
}
static void set3(float *o, float x, float y, float z) { o[0] = x; o[1] = y; o[2] = z; }
static void draw_door(const Vehicle *v, int car, float open) {
    static Vertex dv[12 * 6];
    const ModelHeader *m = &v->model->h;
    float hx, hz, len, side, nose, a = open * DOOR_MAX_DEG * 0.01745329252f, m16[16];
    float y0 = m->bmax[1] * 0.20f, yb = m->bmax[1] * 0.58f, yt = m->bmax[1] * 0.86f, th = 0.07f, in = 0.07f;
    float ux, uz, nx, nz, sk[4][3], tr[4][3], g[4][3], f[2][3], op[4][3];
    uint32_t paint = drive_door_paint(car);
    int n = 0, s;
    drive_door_geom(v, &hx, &hz, &len, &side, &nose);
    ux = side * sinf(a);     /* hinge -> rear edge */
    uz = -nose * cosf(a);
    nx = side * cosf(a);     /* outward normal of the slab */
    nz = nose * sinf(a);
    {   /* the opening in the body side, just proud of the painted door */
        float ox = hx + side * 0.035f, z1 = hz - nose * len;
        set3(op[0], ox, y0, hz); set3(op[1], ox, y0, z1); set3(op[2], ox, yt, z1); set3(op[3], ox, yt, hz);
        n += quad(dv + n, op[0], op[1], op[2], op[3], RGBA(24, 24, 28, 255));
    }
    for (s = 0; s < 2; s++) {   /* outer skin (s = 0) and inner trim (s = 1, th inside) */
        float (*q)[3] = s ? tr : sk, off = s ? -th : 0;
        float bx = hx + side * 0.04f + nx * off, bz = hz + nz * off, ex = bx + ux * len, ez = bz + uz * len;
        set3(q[0], bx, y0, bz); set3(q[1], ex, y0, ez); set3(q[2], ex, yb, ez); set3(q[3], bx, yb, bz);
    }
    n += quad(dv + n, sk[0], sk[1], sk[2], sk[3], shade(paint, 0.95f));
    n += quad(dv + n, tr[0], tr[1], tr[2], tr[3], RGBA(84, 80, 78, 255));
    n += quad(dv + n, tr[3], tr[2], sk[2], sk[3], shade(paint, 1.1f));     /* top sill */
    n += quad(dv + n, tr[1], sk[1], sk[2], tr[2], shade(paint, 0.7f));     /* rear edge */
    n += quad(dv + n, tr[0], sk[0], sk[1], tr[1], shade(paint, 0.6f));     /* bottom edge */
    /* window: a pane leaning in toward the body at the top, rear upper corner rounded forward */
    memcpy(g[0], sk[3], sizeof(g[0]));
    memcpy(g[1], sk[2], sizeof(g[1]));
    set3(g[2], sk[2][0] - nx * in - ux * len * 0.22f, yt, sk[2][2] - nz * in - uz * len * 0.22f);
    set3(g[3], sk[3][0] - nx * in, yt, sk[3][2] - nz * in);
    n += quad(dv + n, g[0], g[1], g[2], g[3], RGBA(58, 70, 84, 255));
    memcpy(f[0], g[3], sizeof(f[0]));
    memcpy(f[1], g[2], sizeof(f[1]));
    f[0][1] -= 0.035f;
    f[1][1] -= 0.035f;
    n += quad(dv + n, f[0], f[1], g[2], g[3], shade(paint, 0.8f));         /* frame along the top */
    vehicle_body_matrix(v, m16);
    r_set_model(m16);
    r_draw_tris(dv, n, 0);
    r_set_model(NULL);
}

void drive_draw(const float eye[3], const float planes[6][4], float far_m) {
    int i, k, n = drive_count();
    draw_skids(planes);
    for (i = 0; i < n; i++) {
        const Vehicle *v = drive_car(i);
        const ModelHeader *m = &v->model->h;
        float m16[16], c[3], rad, dx, dz, d, near_min = 1e9f;
        int in = 1;
        vehicle_body_matrix(v, m16);
        for (k = 0; k < 3; k++)    /* bounding sphere around the box centre */
            c[k] = m16[12 + k] + m16[k] * (m->bmin[0] + m->bmax[0]) * 0.5f +
                   m16[4 + k] * m->bmax[1] * 0.5f + m16[8 + k] * (m->bmin[2] + m->bmax[2]) * 0.5f;
        rad = 0.5f * sqrtf((m->bmax[0] - m->bmin[0]) * (m->bmax[0] - m->bmin[0]) + m->bmax[1] * m->bmax[1] +
                           (m->bmax[2] - m->bmin[2]) * (m->bmax[2] - m->bmin[2]));
        dx = c[0] - eye[0];
        dz = c[2] - eye[2];
        d = sqrtf(dx * dx + dz * dz);
        if (d > far_m + rad) continue;
        for (k = 0; k < 6 && in; k++) {
            float s = planes[k][0] * c[0] + planes[k][1] * c[1] + planes[k][2] * c[2] + planes[k][3];
            if (s < -rad) in = 0;
        }
        if (!in) continue;
        /* the GE does not clip at the near plane: skip a car that reaches behind it (camera inside or
         * brushing against it) instead of drawing torn triangles */
        for (k = 0; k < 8; k++) {
            float x = k & 1 ? m->bmax[0] : m->bmin[0], y = k & 2 ? m->bmax[1] : 0, z = k & 4 ? m->bmax[2] : m->bmin[2];
            float px = m16[12] + m16[0] * x + m16[4] * y + m16[8] * z;
            float py = m16[13] + m16[1] * x + m16[5] * y + m16[9] * z;
            float pz = m16[14] + m16[2] * x + m16[6] * y + m16[10] * z;
            float s = planes[4][0] * px + planes[4][1] * py + planes[4][2] * pz + planes[4][3];
            if (s < near_min) near_min = s;
        }
        if (near_min < 0.02f) continue;
        vehicle_draw(v, d < NEAR_LOD_M ? LOD_NEAR : LOD_FAR);
        if (drive_door_open(i) > 0.002f) draw_door(v, i, drive_door_open(i));
    }
}

/* Speed streaks: thin light lines racing outward at the edges of the view, denser and brighter
 * with speed (no blur: cheap 2D lines). */
static void streaks(float kmh, float start_kmh) {
    static float phase;
    float k, cx = SCR_W * 0.5f, cy = SCR_H * 0.44f;
    int i;
    if (start_kmh <= 0 || kmh < start_kmh) return;
    k = fminf((kmh - start_kmh) / (start_kmh * 1.6f), 1.0f);
    phase += kmh * 0.00028f;
    for (i = 0; i < 10 + (int)(26 * k); i++) {
        unsigned h = (unsigned)i * 2654435761u;
        float ang = (h >> 8 & 1023) / 1023.0f * 6.2831853f;
        float t = fmodf(phase * (0.8f + (h >> 20 & 7) * 0.08f) + (h >> 4 & 255) / 255.0f, 1.0f);
        float r0 = 110 + t * 190, len = 30 + 90 * k * t, ca = cosf(ang), sa = sinf(ang) * 0.62f;
        uint32_t a = (uint32_t)(70 + 170 * k * (1 - t * 0.5f));
        if (fabsf(ca) < 0.3f) continue;                          /* keep the road ahead and the sky clear */
        d2_line(cx + ca * r0, cy + sa * r0, cx + ca * (r0 + len), cy + sa * (r0 + len), 1.5f + 1.5f * k,
                RGBA(255, 255, 255, a));
    }
}

void drive_hud(int metric, int prompt_car) {
    int i = drive_driving();
    if (i < 0) {
        if (prompt_car >= 0) hud_prompt(GLYPH_TRIANGLE " get in", ui_accent());
        return;
    }
    {
        const Vehicle *v = drive_car(i);
        const VehicleProfile *p = v->profile ? v->profile : vprofile_default();
        float speed = vehicle_speed(v), x = 4, y = SCR_H - 40, w;
        char sp[16], unit[8], gear[12];
        streaks(speed * 3.6f, p->streak_kmh);
        snprintf(sp, sizeof(sp), "%.0f", metric ? speed * 3.6f : speed * 2.237f);
        snprintf(unit, sizeof(unit), "%s", metric ? "km/h" : "mph");
        if (v->gear < 0) snprintf(gear, sizeof(gear), "R");
        else if (p->ngears <= 1) snprintf(gear, sizeof(gear), "D");
        else snprintf(gear, sizeof(gear), "%d", v->gear + 1);
        w = 40 + d2_text_width("DRIVE", 1) + d2_text_width(sp, 2) + d2_text_width(unit, 1) + 20;
        ui_panel(x, y, w, 24, ui_accent(), UI_BAR_LEFT | UI_SHADOW, 255);
        d2_text(x + 8, y + 4, "DRIVE", COL_TEXT, 1);
        d2_text(x + 8, y + 14, gear, v->gear < 0 ? COL_WARN : ui_accent(), 1);
        {   /* rev bar under DRIVE (electric: power) */
            float f = p->electric ? v->throttle_out : (v->rpm - p->idle_rpm) / (p->redline_rpm - p->idle_rpm);
            float bw = d2_text_width("DRIVE", 1) - 12;
            if (f < 0) f = 0;
            if (f > 1) f = 1;
            d2_rect(x + 20, y + 16, bw, 4, RGB(230, 222, 212));
            d2_rect(x + 20, y + 16, (int)(bw * f), 4, f > 0.9f ? COL_WARN : ui_accent());
        }
        x += 16 + d2_text_width("DRIVE", 1);
        d2_text(x, y + 5, sp, COL_TEXT, 2);
        d2_text(x + d2_text_width(sp, 2) + 4, y + 12, unit, COL_TEXT_DIM, 1);
    }
}
