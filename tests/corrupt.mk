# Corrupt-data robustness test (tests/test_corrupt_data.c).   make -f tests/corrupt.mk
# Feeds damaged pack/tile/chunk/heightfield/model/JSON/INI files (fixed seed) through every reader,
# including the real chunk streamer (world3d/chunks.c). See docs/CORRUPT_DATA.md.
#
# Sanitizers: -fsanitize=address,undefined. Apple clang 17's ASan runtime hangs before main() on
# macOS 26 (stuck in dyld_shared_cache_iterate_text_swift during shadow setup), so the makefile first
# runs a trivial ASan program under a 10 s alarm. If that fails, the test is built with UBSan only, its
# reader buffers end on PROT_NONE guard pages, and the run goes under libgmalloc (guard page per malloc).
CC       ?= cc
BUILD    := build
DATA     := $(BUILD)/corrupt_testdata
BIN      := $(BUILD)/test_corrupt_data
PY       := tools/.venv/bin/python
SRC      := tests/test_corrupt_data.c src/data/pak.c src/data/textures.c src/data/model.c src/core/json.c src/core/config.c src/world3d/phys.c \
            src/world3d/chunks.c src/world3d/grade.c src/world3d/lod.c src/world3d/mesh.c src/core/prof.c
CFLAGS_T := -std=c99 -O1 -g -Wall -Wextra -Wno-unused-parameter -D_POSIX_C_SOURCE=200809L -fno-omit-frame-pointer \
            -fno-sanitize-recover=all
GMALLOC  := /usr/lib/libgmalloc.dylib

all: run

$(BUILD)/asan_probe.ok:
	@mkdir -p $(BUILD)
	@printf 'int main(void){return 0;}\n' > $(BUILD)/asan_probe.c
	@if $(CC) -fsanitize=address $(BUILD)/asan_probe.c -o $(BUILD)/asan_probe 2>/dev/null && \
	    perl -e 'alarm 10; exec @ARGV' $(BUILD)/asan_probe 2>/dev/null; then echo address,undefined > $@; \
	 else echo undefined > $@; echo "corrupt.mk: AddressSanitizer does not run here; using UBSan + guard pages"; fi
	@rm -rf $(BUILD)/asan_probe $(BUILD)/asan_probe.c $(BUILD)/asan_probe.dSYM

$(BIN): $(SRC) $(wildcard src/*/*.h) tests/corrupt.mk $(BUILD)/asan_probe.ok
	$(CC) $(CFLAGS_T) -fsanitize=$$(cat $(BUILD)/asan_probe.ok) -o $@ $(SRC) -lm

$(DATA)/manifest.json: tools/make_testdata.py tools/pnfmt.py data/textures/default.ptx
	$(PY) tools/make_testdata.py --out $(DATA) >/dev/null

run: $(BIN) $(DATA)/manifest.json
	@if grep -q address $(BUILD)/asan_probe.ok; then \
	    ASAN_OPTIONS=detect_leaks=0 UBSAN_OPTIONS=print_stacktrace=1 $(BIN) $(DATA); \
	 elif [ -f $(GMALLOC) ]; then \
	    DYLD_INSERT_LIBRARIES=$(GMALLOC) MALLOC_PERMIT_INSANE_REQUESTS=1 UBSAN_OPTIONS=print_stacktrace=1 $(BIN) $(DATA) 2>&1 | grep -v '^GuardMalloc'; exit $${PIPESTATUS[0]}; \
	 else UBSAN_OPTIONS=print_stacktrace=1 $(BIN) $(DATA); fi

clean:
	rm -rf $(BIN) $(BIN).dSYM $(DATA) $(BUILD)/asan_probe.ok

.PHONY: all run clean
