/* zone.json "credits" parsing (no UI, unit-tested): see credits.h. */
#include "credits.h"
#include "../core/json.h"
#include <stdio.h>
#include <string.h>

static struct {
    char toast[CREDITS_LEN];
    char lines[CREDITS_LINES][CREDITS_LEN];
    int n;
} C;

static void copy(char *dst, const char *src) { snprintf(dst, CREDITS_LEN, "%s", src ? src : ""); }

int credits_parse(char *text) {
    JDoc d;
    JNode *cr, *ln, *it;
    C.n = 0;
    C.toast[0] = 0;
    if (!text || json_parse(&d, text) != 0) return 0;
    cr = json_get(d.root, "credits");
    if (cr && cr->type == J_OBJ) {
        copy(C.toast, json_str(json_get(cr, "toast"), ""));
        ln = json_get(cr, "lines");
        for (it = ln && ln->type == J_ARR ? ln->child : NULL; it && C.n < CREDITS_LINES; it = it->next)
            if (it->type == J_STR && it->str[0]) copy(C.lines[C.n++], it->str);
    }
    json_free(&d);
    return C.n;
}

int credits_load(const char *path) {
    size_t sz;
    char *text = plat_load_file(path, &sz);
    int n;
    if (!text) { C.n = 0; C.toast[0] = 0; return 0; }
    n = credits_parse(text);
    plat_free_aligned(text);
    return n;
}

void credits_clear(void) { C.n = 0; C.toast[0] = 0; }

const char *credits_toast(void) { return C.toast; }
int credits_count(void) { return C.n; }
const char *credits_line(int i) { return i >= 0 && i < C.n ? C.lines[i] : ""; }

