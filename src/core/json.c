#include "json.h"
#include <stdlib.h>
#include <string.h>

#define BLOCK_NODES 256
/* Containers nest by recursion, so a hostile file could exhaust the (small) PSP thread stack. Real files
 * nest 4 levels at most. */
#define JSON_MAX_DEPTH 64
typedef struct Block { struct Block *next; int used; JNode nodes[BLOCK_NODES]; } Block;
typedef struct { char *s; char *start; JDoc *d; int depth; } P;

static JNode *new_node(JDoc *d) {
    Block *b = d->blocks;
    if (!b || b->used == BLOCK_NODES) {
        b = calloc(1, sizeof(Block));
        if (!b) return NULL;
        b->next = d->blocks;
        d->blocks = b;
    }
    memset(&b->nodes[b->used], 0, sizeof(JNode));
    return &b->nodes[b->used++];
}

static void ws(P *p) { while (*p->s == ' ' || *p->s == '\t' || *p->s == '\n' || *p->s == '\r') p->s++; }
static int fail(P *p, const char *m) { if (!p->d->error) { p->d->error = m; p->d->err_pos = (int)(p->s - p->start); } return -1; }

static void put_utf8(char **o, unsigned cp) {
    char *w = *o;
    if (cp < 0x80) *w++ = (char)cp;
    else if (cp < 0x800) { *w++ = (char)(0xC0 | (cp >> 6)); *w++ = (char)(0x80 | (cp & 0x3F)); }
    else { *w++ = (char)(0xE0 | (cp >> 12)); *w++ = (char)(0x80 | ((cp >> 6) & 0x3F)); *w++ = (char)(0x80 | (cp & 0x3F)); }
    *o = w;
}

static int parse_string(P *p, const char **out) {
    char *w, *r;
    if (*p->s != '"') return fail(p, "expected string");
    r = w = ++p->s;
    *out = w;
    while (*r && *r != '"') {
        if (*r == '\\') {
            r++;
            switch (*r) {
            case 'n': *w++ = '\n'; r++; break;
            case 't': *w++ = '\t'; r++; break;
            case 'r': *w++ = '\r'; r++; break;
            case 'b': *w++ = '\b'; r++; break;
            case 'f': *w++ = '\f'; r++; break;
            case 'u': {
                unsigned cp = 0; int i;
                for (i = 1; i <= 4; i++) {
                    char c = r[i];
                    cp <<= 4;
                    if (c >= '0' && c <= '9') cp |= c - '0';
                    else if (c >= 'a' && c <= 'f') cp |= c - 'a' + 10;
                    else if (c >= 'A' && c <= 'F') cp |= c - 'A' + 10;
                    else { p->s = r; return fail(p, "bad \\u escape"); }
                }
                put_utf8(&w, cp);
                r += 5;
                break;
            }
            case 0: p->s = r; return fail(p, "unterminated string");
            default: *w++ = *r++; break;
            }
        } else *w++ = *r++;
    }
    if (*r != '"') { p->s = r; return fail(p, "unterminated string"); }
    p->s = r + 1;
    *w = 0;
    return 0;
}

static int parse_value(P *p, JNode *n);

static int parse_container(P *p, JNode *n, int obj) {
    JNode *last = NULL;
    char close = obj ? '}' : ']';
    n->type = obj ? J_OBJ : J_ARR;
    if (p->depth >= JSON_MAX_DEPTH) return fail(p, "nesting too deep");
    p->depth++;
    p->s++;
    ws(p);
    if (*p->s == close) { p->s++; p->depth--; return 0; }
    for (;;) {
        JNode *c = new_node(p->d);
        const char *key = NULL;
        if (!c) return fail(p, "out of memory");
        ws(p);
        if (obj) {
            if (parse_string(p, &key)) return -1;
            ws(p);
            if (*p->s != ':') return fail(p, "expected ':'");
            p->s++;
        }
        if (parse_value(p, c)) return -1;
        c->key = key;
        if (last) last->next = c; else n->child = c;
        last = c;
        n->n++;
        ws(p);
        if (*p->s == ',') { p->s++; continue; }
        if (*p->s == close) { p->s++; p->depth--; return 0; }
        return fail(p, obj ? "expected ',' or '}'" : "expected ',' or ']'");
    }
}

static int parse_value(P *p, JNode *n) {
    ws(p);
    switch (*p->s) {
    case '{': return parse_container(p, n, 1);
    case '[': return parse_container(p, n, 0);
    case '"': n->type = J_STR; return parse_string(p, &n->str);
    case 't': if (!strncmp(p->s, "true", 4)) { n->type = J_BOOL; n->num = 1; p->s += 4; return 0; } break;
    case 'f': if (!strncmp(p->s, "false", 5)) { n->type = J_BOOL; n->num = 0; p->s += 5; return 0; } break;
    case 'n': if (!strncmp(p->s, "null", 4)) { n->type = J_NULL; p->s += 4; return 0; } break;
    default: {
        char *end;
        double v;
        /* JSON numbers start with '-' or a digit; this also keeps strtod's "inf"/"nan"/hex forms out. */
        if (*p->s != '-' && (*p->s < '0' || *p->s > '9')) break;
        v = strtod(p->s, &end);
        if (end != p->s) {
            if (!(v - v == 0)) return fail(p, "number out of range");   /* 1e999 -> inf: keep it out of int casts */
            n->type = J_NUM; n->num = v; p->s = end; return 0;
        }
    }
    }
    return fail(p, "unexpected character");
}

int json_parse(JDoc *d, char *text) {
    P p;
    memset(d, 0, sizeof(*d));
    if (!text) { d->error = "no text"; return -1; }
    p.s = p.start = text;
    p.d = d;
    p.depth = 0;
    if ((unsigned char)p.s[0] == 0xEF && (unsigned char)p.s[1] == 0xBB && (unsigned char)p.s[2] == 0xBF) p.s += 3;
    d->root = new_node(d);
    if (!d->root) { d->error = "out of memory"; return -1; }
    if (parse_value(&p, d->root) == 0) {
        ws(&p);
        if (*p.s == 0) return 0;
        fail(&p, "trailing characters after JSON value");
    }
    /* Free the partial tree now: callers may skip json_free on error (json_free stays safe to call). */
    {
        const char *e = d->error;
        int pos = d->err_pos;
        json_free(d);
        d->error = e ? e : "parse error";
        d->err_pos = pos;
    }
    return -1;
}

void json_free(JDoc *d) {
    Block *b = d->blocks;
    while (b) { Block *n = b->next; free(b); b = n; }
    d->blocks = NULL;
    d->root = NULL;
}

JNode *json_get(const JNode *o, const char *key) {
    JNode *c;
    if (!o || o->type != J_OBJ) return NULL;
    for (c = o->child; c; c = c->next) if (c->key && !strcmp(c->key, key)) return c;
    return NULL;
}
JNode *json_at(const JNode *a, int i) {
    JNode *c;
    if (!a || (a->type != J_ARR && a->type != J_OBJ)) return NULL;
    for (c = a->child; c && i > 0; c = c->next) i--;
    return c;
}
double json_num(const JNode *n, double def) { return n && (n->type == J_NUM || n->type == J_BOOL) ? n->num : def; }
const char *json_str(const JNode *n, const char *def) { return n && n->type == J_STR ? n->str : def; }
int json_bool(const JNode *n, int def) { return n && (n->type == J_BOOL || n->type == J_NUM) ? n->num != 0 : def; }

int json_escape(char *buf, int cap, int len, const char *s) {
#define PUT(c) do { if (len < cap - 1) buf[len] = (c); len++; } while (0)
    PUT('"');
    for (; *s; s++) {
        unsigned char c = (unsigned char)*s;
        if (c == '"' || c == '\\') { PUT('\\'); PUT(c); }
        else if (c == '\n') { PUT('\\'); PUT('n'); }
        else if (c < 0x20) { PUT(' '); }
        else PUT(c);
    }
    PUT('"');
    if (cap > 0) buf[len < cap ? len : cap - 1] = 0;
    return len;
#undef PUT
}
