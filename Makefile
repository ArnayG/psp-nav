# PSP build (EBOOT.PBP) via the pspsdk build.mak.
#   make                                  -> EBOOT.PBP (title "PSP Nav")
#   make install-psp PSP_ROOT=/Volumes/X  -> copies EBOOT + data/ to X/PSP/GAME/PSPNAV/ (release: listed campuses
#                                            + homes; PKG_FLAGS="--campuses all", "--public", "--prune")
#   make package-size                     -> package size of every option (docs/INSTALL.md)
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

# ARK-4/FW 6.60. MEMSIZE remains integer 1 for PSP-2000/3000 extended user memory.
PSP_FW_VERSION = 660
PSP_LARGE_MEMORY = 1
SFOFLAGS = -d BOOTABLE=1 -s CATEGORY=MG -s DISC_ID=PSPNV0001 -s PSP_SYSTEM_VER=6.60
LDFLAGS = -Wl,--wrap=_sbrk,-Map,build/psp/pspnav.map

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

# ---- install to a Memory Stick (or the PSP in USB mode): see install-psp below ----
# PSPSDK does not add prerequisites for SFO settings.
$(PSP_EBOOT_SFO): Makefile

PYTHON ?= python3
PSP_DATA ?= data
check-psp: EBOOT.PBP
	$(PYTHON) scripts/psp_package.py EBOOT.PBP
	$(CC) --version > build/psp/compiler.txt
	$(PYTHON) -c 'import hashlib, pathlib; print(hashlib.sha256(pathlib.Path("$(PSPSDK)/lib/build.mak").read_bytes()).hexdigest())' > build/psp/sdk-build-rules.sha256
	$(PSPBIN)/psp-nm -n $(TARGET).elf > build/psp/pspnav.symbols.txt
	$(PSPBIN)/psp-objdump -h $(TARGET).elf > build/psp/pspnav.sections.txt
	$(PSPBIN)/psp-objdump -s -j .lib.stub $(TARGET).elf > build/psp/pspnav.imports.txt
	@! grep -E ' (sceKernelFindModuleByName|sceKernelLoadModuleByID|sceGeEdramSetSize|sceKernelQueryMemoryPartitionInfo)$$' build/psp/pspnav.symbols.txt

# Validate the public manifest before copying, then verify each copied file.
install-psp: check-psp
	@if [ -z "$(PSP_ROOT)" ]; then echo "usage: make install-psp PSP_ROOT=/Volumes/<memstick>"; exit 1; fi
	$(PYTHON) scripts/psp_package.py EBOOT.PBP --data "$(PSP_DATA)" --stick "$(PSP_ROOT)" $(PKG_FLAGS)

package-size: EBOOT.PBP
	$(PYTHON) scripts/psp_package.py EBOOT.PBP --data "$(PSP_DATA)" --size

.PHONY: check-psp install-psp package-size
