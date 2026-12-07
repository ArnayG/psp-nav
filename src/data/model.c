#include "model.h"
#include "../platform/plat.h"
#include <math.h>
#include <stdio.h>
#include <string.h>

#define MODEL_MAX_BYTES (1024u * 1024u)

typedef struct {
    SubMesh mesh;              /* kind = body or wheel part index */
    uint32_t material_flags, reserved;
} ModelSubMesh;
PN_STATIC_ASSERT(sizeof(ModelSubMesh) == 16, model_submesh);

static int valid_coord(float v) { return v >= -100.0f && v <= 100.0f; }

static int bad(const char **err, const char *message) {
    if (err) *err = message;
    return -1;
}

static int valid_header(const ModelHeader *h) {
    const ModelWheel *w = h->wheels;
    int i, j;
    for (i = 0; i < 3; i++) {
        if (!valid_coord(h->bmin[i]) || !valid_coord(h->bmax[i]) ||
            h->bmax[i] - h->bmin[i] < 0.05f ||
            !valid_coord(h->seat[i]) || !valid_coord(h->exit[i])) return 0;
    }
    for (i = 0; i < MODEL_WHEELS; i++) {
        if (!(w[i].radius >= 0.05f && w[i].radius <= 2.0f)) return 0;
        for (j = 0; j < 3; j++)
            if (!valid_coord(w[i].pos[j])) return 0;
    }
    return fminf(w[MODEL_FL].pos[2], w[MODEL_FR].pos[2]) -
           fmaxf(w[MODEL_RL].pos[2], w[MODEL_RR].pos[2]) >= 0.1f &&
           w[MODEL_FL].pos[0] - w[MODEL_FR].pos[0] >= 0.1f &&
           w[MODEL_RL].pos[0] - w[MODEL_RR].pos[0] >= 0.1f;
}

int model_parse(RuntimeModel *m, const void *blob, size_t size, const char **err) {
    const unsigned char *p = blob;
    RuntimeModel parsed = {0};
    size_t remaining;
    int i;
    memset(m, 0, sizeof(*m));
    if (err) *err = NULL;
    if (!p || ((uintptr_t)p & 3) || size < sizeof(ModelHeader) || size > MODEL_MAX_BYTES)
        return bad(err, "bad PNMD size or alignment");
    memcpy(&parsed.h, p, sizeof(parsed.h));
    if (memcmp(parsed.h.magic, "PNMD", 4) || parsed.h.version != PN_FMT_VERSION)
        return bad(err, "bad PNMD magic or version");
    if (parsed.h.submesh_count < 2 * MODEL_PARTS || parsed.h.submesh_count > 2 * MODEL_PARTS + 2 ||
        parsed.h.reserved[0] || parsed.h.reserved[1] ||
        !valid_header(&parsed.h)) return bad(err, "invalid PNMD header");

    p += sizeof(parsed.h);
    remaining = size - sizeof(parsed.h);
    for (i = 0; i < parsed.h.submesh_count; i++) {
        ModelSubMesh sub;
        ModelMesh *slot;
        uint32_t j;
        size_t bytes;
        if (remaining < sizeof(sub)) return bad(err, "truncated PNMD submesh header");
        memcpy(&sub, p, sizeof(sub));
        remaining -= sizeof(sub);
        p += sizeof(sub);
        if (sub.mesh.kind >= MODEL_PARTS || sub.mesh.prim != VT_GEOM_TRI ||
            (sub.mesh.lod != LOD_NEAR && sub.mesh.lod != LOD_FAR) ||
            (sub.material_flags != 0 && (sub.material_flags != MODEL_MATERIAL_EMISSIVE || sub.mesh.kind != 0)) ||
            sub.reserved || !sub.mesh.vertex_count ||
            sub.mesh.vertex_count % 3 || sub.mesh.vertex_count > remaining / sizeof(Vertex))
            return bad(err, "invalid PNMD submesh");
        slot = sub.material_flags ? &parsed.lamps[sub.mesh.lod - 1]
                                  : &parsed.meshes[sub.mesh.kind][sub.mesh.lod - 1];
        if (slot->vertices) return bad(err, "duplicate PNMD submesh");
        slot->count = sub.mesh.vertex_count;
        slot->vertices = (const Vertex *)p;
        for (j = 0; j < slot->count; j++) {
            Vertex v;
            memcpy(&v, p + j * sizeof(v), sizeof(v));
            if (!valid_coord(v.x) || !valid_coord(v.y) || !valid_coord(v.z))
                return bad(err, "invalid PNMD vertex");
        }
        bytes = slot->count * sizeof(Vertex);
        remaining -= bytes;
        p += bytes;
    }
    if (remaining) return bad(err, "trailing bytes in PNMD");
    for (i = 0; i < MODEL_PARTS; i++)
        if (!parsed.meshes[i][0].vertices || !parsed.meshes[i][1].vertices)
            return bad(err, "missing PNMD body or wheel mesh");
    *m = parsed;
    return 0;
}

int model_load(RuntimeModel *m, const char *path, const char **err) {
    size_t size = 0;
    void *blob = plat_load_file(path, &size);
    if (!blob) {
        memset(m, 0, sizeof(*m));
        return bad(err, "could not load PNMD file");
    }
    if (model_parse(m, blob, size, err)) {
        plat_free_aligned(blob);
        return -1;
    }
    plat_cache_flush(blob, size);
    m->owned_blob = blob;
    return 0;
}

void model_close(RuntimeModel *m) {
    if (m->owned_blob) plat_free_aligned(m->owned_blob);
    memset(m, 0, sizeof(*m));
}

static int token(const char *s) {
    size_t i;
    for (i = 0; i < MODEL_ID_SIZE; i++) {
        char c = s[i];
        if (!c) return i != 0;
        if (!((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_' || c == '-')) return 0;
    }
    return 0;
}

int model_placement(VehiclePlacement *p, const JNode *entry) {
    const JNode *v = json_get(entry, "variant");
    const JNode *x = json_get(entry, "x"), *z = json_get(entry, "z"), *yaw = json_get(entry, "yaw_deg");
    const char *name = json_str(json_get(entry, "model"), "");
    const char *variant = v ? json_str(v, "") : "default";
    if (!token(name) || !token(variant) || !x || x->type != J_NUM || !z || z->type != J_NUM ||
        !yaw || yaw->type != J_NUM || !(fabs(x->num) <= 1e6 && fabs(z->num) <= 1e6 && isfinite(yaw->num)))
        return -1;
    strcpy(p->model, name);
    strcpy(p->variant, variant);
    p->x = (float)x->num;
    p->z = (float)z->num;
    p->yaw_deg = (float)fmod(yaw->num, 360.0);
    if (p->yaw_deg < 0) p->yaw_deg += 360.0f;
    return 0;
}

int model_relpath(const VehiclePlacement *p, char *path, size_t size) {
    int n;
    if (!token(p->model) || !token(p->variant)) return -1;
    if (!strcmp(p->variant, "default"))
        n = snprintf(path, size, "models/%s.pnmd", p->model);
    else
        n = snprintf(path, size, "private/models/%s_%s.pnmd", p->model, p->variant);
    return n >= 0 && (size_t)n < size ? 0 : -1;
}
