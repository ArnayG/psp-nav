/* PNMD runtime vehicle models. Binary layout in docs/PNMD.md. */
#ifndef PN_MODEL_H
#define PN_MODEL_H
#include <stddef.h>
#include "formats.h"
#include "../core/json.h"

enum { MODEL_FL, MODEL_FR, MODEL_RL, MODEL_RR, MODEL_WHEELS };
enum { MODEL_PARTS = 1 + MODEL_WHEELS, MODEL_ID_SIZE = 32 };
enum { MODEL_MATERIAL_EMISSIVE = 1 };

typedef struct { float pos[3], radius; } ModelWheel;
typedef struct {
    char magic[4];
    uint16_t version, submesh_count;
    float bmin[3], bmax[3];
    ModelWheel wheels[MODEL_WHEELS];
    float seat[3], exit[3];
    uint32_t reserved[2];
} ModelHeader;
PN_STATIC_ASSERT(sizeof(ModelHeader) == 128, model_header);

typedef struct {
    const Vertex *vertices;
    uint32_t count;
} ModelMesh;

typedef struct {
    ModelHeader h;
    ModelMesh meshes[MODEL_PARTS][2];  /* body then wheels, each indexed by lod - 1 */
    ModelMesh lamps[2];               /* optional emissive body overlays, indexed by lod - 1 */
    void *owned_blob;
} RuntimeModel;

/* A parsed view borrows the blob. A loaded model owns it. Close before reusing either object.
 * Return 0 on success and -1 with an optional static error message on failure. */
int model_parse(RuntimeModel *m, const void *blob, size_t size, const char **err);
int model_load(RuntimeModel *m, const char *path, const char **err);
void model_close(RuntimeModel *m);

typedef struct {
    char model[MODEL_ID_SIZE], variant[MODEL_ID_SIZE];
    float x, z, yaw_deg;
} VehiclePlacement;

/* Read one zone.json vehicles entry and produce a data-dir relative model path. */
int model_placement(VehiclePlacement *p, const JNode *entry);
int model_relpath(const VehiclePlacement *p, char *path, size_t size);
#endif
