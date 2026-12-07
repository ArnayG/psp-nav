# PSP build (EBOOT.PBP) via the pspsdk build.mak.
#   make                                  -> EBOOT.PBP (title "PSP Nav")
#   make install-psp PSP_ROOT=/Volumes/X  -> copies EBOOT + data/ to X/PSP/GAME/PSPNAV/
# Toolchain: defaults to the repo-local toolchain/pspdev (override with PSPDEV=...).
PSPDEV ?= $(CURDIR)/toolchain/pspdev
export PSPDEV
PATH := $(PSPDEV)/bin:$(PATH)
export PATH
PSPSDK := $(PSPDEV)/psp/sdk

TARGET  = pspnav
OBJDIR  = build/psp/obj

COMMON_SRC := $(wildcard src/*.c src/core/*.c src/data/*.c src/gps/*.c src/ui/*.c src/map2d/*.c src/world3d/*.c src/travel/*.c)
COMMON_SRC := $(filter-out src/gps/gps_usb_stub.c,$(COMMON_SRC))
SRC  := $(COMMON_SRC) $(wildcard src/platform/psp/*.c) src/audio/sfx.c src/audio/audio_out_psp.c
OBJS := $(patsubst src/%.c,$(OBJDIR)/%.o,$(SRC))

CFLAGS   = -O2 -G0 -Wall -std=gnu99 -Wno-unused-parameter
ASFLAGS  = $(CFLAGS)
LIBS     = -lpspgum -lpspgu -lpsputility -lpspusbgps -lpspusbacc -lpspusb -lpsprtc -lpsppower -lpspaudio -lm

# Memory: build.mak defaults to MEMSIZE=2 for FW > 3.90 and prints a make-level (not compiler)
# notice when PSP_LARGE_MEMORY=1 is set. We still pick MEMSIZE=1: it is the long-standing SFO flag
# that ARK-4 and PPSSPP both honour to give homebrew the PSP-2000/3000 extended user memory.
PSP_LARGE_MEMORY = 1

EXTRA_TARGETS   = EBOOT.PBP
PSP_EBOOT_TITLE = PSP Nav
PSP_EBOOT_ICON  = assets/ICON0.PNG

include $(PSPSDK)/lib/build.mak

# GNU make 3.81 (macOS) looks up recipe commands with its startup PATH, so use absolute tool paths.
PSPBIN   := $(PSPDEV)/bin
CC       := $(PSPBIN)/psp-gcc
CXX      := $(PSPBIN)/psp-g++
AS       := $(PSPBIN)/psp-gcc
LD       := $(PSPBIN)/psp-gcc
STRIP    := $(PSPBIN)/psp-strip
MKSFO    := $(PSPBIN)/mksfoex
PACK_PBP := $(PSPBIN)/pack-pbp
FIXUP    := $(PSPBIN)/psp-fixup-imports

$(OBJDIR)/%.o: src/%.c
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -MMD -MP -c $< -o $@

-include $(OBJS:.o=.d)

EXTRA_CLEAN += $(OBJS) $(OBJS:.o=.d)

# ---- install to a Memory Stick (or the PSP in USB mode) ----
PSP_GAME_DIR = $(PSP_ROOT)/PSP/GAME/PSPNAV
install-psp: EBOOT.PBP
	@if [ -z "$(PSP_ROOT)" ]; then echo "usage: make install-psp PSP_ROOT=/Volumes/<memstick>"; exit 1; fi
	@if [ ! -d "$(PSP_ROOT)" ]; then echo "PSP_ROOT $(PSP_ROOT) does not exist"; exit 1; fi
	mkdir -p "$(PSP_GAME_DIR)/data/sim"
	cp EBOOT.PBP "$(PSP_GAME_DIR)/"
	for f in manifest.json config.ini landmarks.json universities.json; do \
	  if [ -f data/$$f ]; then cp data/$$f "$(PSP_GAME_DIR)/data/"; fi; done
	cp data/sim/*.gpx "$(PSP_GAME_DIR)/data/sim/" 2>/dev/null || true
	mkdir -p "$(PSP_GAME_DIR)/data/landmarks" && cp data/landmarks/*.json "$(PSP_GAME_DIR)/data/landmarks/" 2>/dev/null || true
	mkdir -p "$(PSP_GAME_DIR)/data/world" && cp data/world/world.bin "$(PSP_GAME_DIR)/data/world/" 2>/dev/null || true
	mkdir -p "$(PSP_GAME_DIR)/data/textures"
	cp data/textures/*.ptx "$(PSP_GAME_DIR)/data/textures/"
	mkdir -p "$(PSP_GAME_DIR)/data/models"
	cp data/models/mercedes_190d.pnmd "$(PSP_GAME_DIR)/data/models/"
	for d in data/regions/*/; do [ -d "$$d" ] || continue; id=$$(basename $$d); \
	  mkdir -p "$(PSP_GAME_DIR)/data/regions/$$id"; \
	  for f in region.json tiles.pak; do if [ -f $$d$$f ]; then cp $$d$$f "$(PSP_GAME_DIR)/data/regions/$$id/"; fi; done; done
	for d in data/zones/*/; do [ -d "$$d" ] || continue; id=$$(basename $$d); \
	  mkdir -p "$(PSP_GAME_DIR)/data/zones/$$id"; \
	  for f in zone.json chunks.pak height.bin lights.bin; do if [ -f $$d$$f ]; then cp $$d$$f "$(PSP_GAME_DIR)/data/zones/$$id/"; fi; done; done
	@echo "Installed to $(PSP_GAME_DIR)"

.PHONY: install-psp
