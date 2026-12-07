/* Tests: zone.json "credits" (src/ui/credits_data.c): toast + lines, missing/odd keys, the line cap. */
#include "../src/ui/credits.h"
#include <stdio.h>
#include <string.h>

extern int g_tfail, g_tpass;
#define CHECK(c, ...) do { if (c) g_tpass++; else { g_tfail++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

void test_credits_all(void) {
    char a[] = "{\"id\": \"u_berkeley\", \"credits\": {\"toast\": \"Data: OpenStreetMap, USGS 3DEP, Berkeley Simulator by rikh1l\","
               " \"lines\": [\"Map data: OpenStreetMap contributors (ODbL)\", \"\", 7, \"Berkeley Simulator by rikh1l\"]}}";
    char b[] = "{\"id\": \"stanford\"}";
    char c[] = "{\"credits\": \"just a string\"}";
    char d[8192], bad[] = "{\"credits\": {\"toast\": ";
    int i, len;
    CHECK(credits_parse(a) == 2, "two non-empty string lines, got %d", credits_count());
    CHECK(!strcmp(credits_toast(), "Data: OpenStreetMap, USGS 3DEP, Berkeley Simulator by rikh1l"), "toast %s", credits_toast());
    CHECK(!strcmp(credits_line(1), "Berkeley Simulator by rikh1l"), "line 1 %s", credits_line(1));
    CHECK(!strcmp(credits_line(5), ""), "out of range line is empty");
    CHECK(credits_parse(b) == 0 && !credits_toast()[0], "no credits key clears the previous zone's");
    CHECK(credits_parse(c) == 0 && !credits_toast()[0], "credits must be an object");
    CHECK(credits_parse(bad) == 0 && !credits_toast()[0], "broken JSON gives no credits");
    CHECK(credits_parse(NULL) == 0, "NULL text");
    len = snprintf(d, sizeof(d), "{\"credits\": {\"toast\": \"t\", \"lines\": [");
    for (i = 0; i < 14; i++)
        len += snprintf(d + len, sizeof(d) - (size_t)len, "%s\"line %d with a long tail of text that goes past the buffer size limit of the credits "
                        "module, so it must be cut cleanly without overflowing anything at all, even when it is much longer than that, "
                        "and this tail keeps going for a good while longer so that it passes even a generous limit\"", i ? "," : "", i);
    snprintf(d + len, sizeof(d) - (size_t)len, "]}}");
    CHECK(credits_parse(d) == CREDITS_LINES, "capped at %d lines, got %d", CREDITS_LINES, credits_count());
    CHECK((int)strlen(credits_line(0)) == CREDITS_LEN - 1, "long line cut to %d, got %d", CREDITS_LEN - 1, (int)strlen(credits_line(0)));
}
