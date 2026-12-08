/* Tests: UTF-8 decoding and transliteration for the bitmap font (src/core/utf8.c): accented campus names
 * draw as their base letters (never '?'), ligatures expand, broken bytes draw nothing, ui_fit-style cuts
 * land on whole characters. */
#include "../src/core/utf8.h"
#include <stdio.h>
#include <string.h>

extern int g_tfail, g_tpass;
#define CHECK(c, ...) do { if (c) g_tpass++; else { g_tfail++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

/* what the screen shows for s (glyph slots as chars) */
static void shown(const char *s, char *out, int n) {
    int k = 0;
    while (*s && k < n - 4) {
        char g[4];
        int i, c = utf8_glyphs(utf8_next(&s), g);
        for (i = 0; i < c; i++) out[k++] = g[i];
    }
    out[k] = 0;
}

static void expect(const char *in, const char *want) {
    char got[128];
    shown(in, got, sizeof(got));
    CHECK(!strcmp(got, want), "\"%s\" shows \"%s\", want \"%s\"", in, got, want);
    CHECK(utf8_display_len(in) == (int)strlen(want), "\"%s\" width %d, want %d", in, utf8_display_len(in), (int)strlen(want));
}

void test_utf8_all(void) {
    unsigned cp;
    int i;
    char g[4], buf[64];
    const char *p;
    /* campus and place names */
    expect("Coupa Caf\xc3\xa9", "Coupa Cafe");
    expect("Universit\xc3\xa9 de Montr\xc3\xa9" "al", "Universite de Montreal");
    expect("ETH Z\xc3\xbcrich", "ETH Zurich");
    expect("S\xc3\xa3o Paulo", "Sao Paulo");
    expect("Espa\xc3\xb1" "a", "Espana");
    expect("K\xc3\xb8" "benhavn", "Kobenhavn");
    expect("Stra\xc3\x9f" "e", "Strasse");
    expect("\xc3\x86r\xc3\xb8", "AEro");
    expect("\xc5\x81\xc3\xb3" "d\xc5\xba", "Lodz");                 /* Latin Extended-A */
    expect("Pozna\xc5\x84", "Poznan");
    expect("\xc4\x8c" "esk\xc3\xa9 Bud\xc4\x9bjovice", "Ceske Budejovice");
    expect("\xc4\xb0stanbul Teknik \xc3\x9cniversitesi", "Istanbul Teknik Universitesi");
    expect("\xc5\x92uvre", "OEuvre");
    expect("Cluj-Napoca \xc8\x98" "coala", "Cluj-Napoca Scoala");    /* comma-below S */
    expect("Cafe\xcc\x81", "Cafe");                                  /* decomposed: combining acute dropped */
    expect("Rock \xe2\x80\x93 Roll \xe2\x80\x9cquoted\xe2\x80\x9d it\xe2\x80\x99s\xe2\x80\xa6", "Rock - Roll \"quoted\" it's...");
    expect("\xc2\xa9 OSM", "\x01 OSM");
    expect("20\xc2\xb0", "20\x06");
    /* every Latin-1 / Extended-A letter has a base form: none draws '?' */
    for (cp = 0xC0; cp <= 0x17F; cp++) {
        int n = utf8_glyphs(cp, g), bad = 0;
        for (i = 0; i < n; i++) bad |= g[i] == '?' || !((g[i] >= 'A' && g[i] <= 'Z') || (g[i] >= 'a' && g[i] <= 'z') || g[i] == 'x' || g[i] == '/');
        CHECK(n >= 1 && n <= 2 && !bad, "U+%04X draws %d glyph(s) '%.*s'", cp, n, n, g);
    }
    /* no Latin base form: '?' (one cell) */
    expect("\xe5\x8c\x97\xe4\xba\xac", "??");                      /* CJK */
    expect("\xd0\x9c\xd0\x93\xd0\xa3", "???");                       /* Cyrillic */
    /* broken bytes draw nothing and never run past the NUL */
    expect("ab\xc3", "ab");                                          /* truncated */
    expect("a\xa9" "b", "ab");                                       /* stray continuation */
    expect("\xe2\x80", "");
    p = "\xf0\x9f\x8e\x93x";                                         /* 4-byte (emoji) then x */
    cp = utf8_next(&p);
    CHECK(cp == 0x1F393 && *p == 'x', "4-byte sequence decoded (U+%X)", cp);
    /* fitting cuts at whole characters and counts cells, not bytes */
    utf8_fit(buf, sizeof(buf), "Montr\xc3\xa9" "al", 8);
    CHECK(!strcmp(buf, "Montr\xc3\xa9" "al"), "8-cell name fits in 8 cells (got \"%s\")", buf);
    utf8_fit(buf, sizeof(buf), "Montr\xc3\xa9" "al", 7);
    CHECK(!strcmp(buf, "Montr.."), "cut to 5 cells + .. (got \"%s\")", buf);
    utf8_fit(buf, sizeof(buf), "Caf\xc3\xa9 Zurich", 6);
    CHECK(!strcmp(buf, "Caf\xc3\xa9.."), "cut keeps the whole e-acute (got \"%s\")", buf);
    utf8_fit(buf, 6, "\xc3\xa9\xc3\xa9\xc3\xa9\xc3\xa9", 10);   /* byte limit: no split sequence */
    CHECK(utf8_display_len(buf) >= 1 && strchr(buf, 0) - buf <= 5, "byte-limited fit stays valid (\"%s\")", buf);
    for (i = 0; buf[i]; i++) if ((unsigned char)buf[i] == 0xC3) CHECK((unsigned char)buf[i + 1] == 0xA9, "no split e-acute");
    utf8_fit(buf, sizeof(buf), "Plain text", 40);
    CHECK(!strcmp(buf, "Plain text"), "ASCII unchanged");
    {
        const char *ligature = "\xc3\x86" "BCD";
        int capacity, cells;
        for (capacity = 0; capacity <= 4; capacity++)
            for (cells = 0; cells <= 3; cells++) {
                char guarded[6];
                int j, dots = capacity < 3 ? capacity - 1 : 2;
                if (dots > cells) dots = cells;
                memset(guarded, 'X', sizeof(guarded));
                utf8_fit(guarded + 1, capacity, ligature, cells);
                CHECK(guarded[0] == 'X' && guarded[1 + capacity] == 'X', "fit stays within %d bytes", capacity);
                if (capacity) {
                    for (j = 0; j < dots; j++) CHECK(guarded[1 + j] == '.', "suffix fits %d cells", cells);
                    CHECK(guarded[1 + dots] == '\0' && utf8_display_len(guarded + 1) <= cells,
                          "fit emits whole glyphs within %d cells", cells);
                }
            }
        utf8_fit(buf, sizeof(buf), ligature, 4);
        CHECK(!strcmp(buf, "\xc3\x86.."), "keep the complete expanding ligature when it fits");
    }
}
