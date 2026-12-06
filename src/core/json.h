/* Small DOM JSON parser (own code). Parses in place: strings point into the (modified) text buffer. */
#ifndef PN_JSON_H
#define PN_JSON_H

enum { J_NULL, J_BOOL, J_NUM, J_STR, J_ARR, J_OBJ };
typedef struct JNode {
    int type, n;            /* n = child count for arrays/objects */
    double num;             /* J_NUM, J_BOOL (0/1) */
    const char *str;        /* J_STR */
    const char *key;        /* member name when inside an object */
    struct JNode *child, *next;
} JNode;
typedef struct JDoc { JNode *root; void *blocks; const char *error; int err_pos; } JDoc;

int    json_parse(JDoc *d, char *text);   /* 0 = ok; text must stay alive while d is used */
void   json_free(JDoc *d);
JNode *json_get(const JNode *obj, const char *key);
JNode *json_at(const JNode *arr, int i);
double json_num(const JNode *n, double def);
const char *json_str(const JNode *n, const char *def);
int    json_bool(const JNode *n, int def);
/* Append s to buf as a JSON string literal (with quotes). Returns new length. */
int    json_escape(char *buf, int cap, int len, const char *s);
#endif
