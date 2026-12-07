# Untextured material fallback

PNCK v2 near-LOD draws now multiply their baked vertex RGB by the material's mean base-tile RGB whenever the texture is unsampled. PNTX loading calculates the mean from the actual indexed texels, rounded to the nearest byte per channel. The renderer combines it with the current daylight colour and uses the existing GU/GL ambient state. The fallback uses the cached vertex buffers and adds no frame allocations or texture fetches.

The shipped `default.mean` and `world.mean` companions supply colours when their PNTX packs are missing or unreadable. The pack's texels take precedence when present. Materials with no available mean retain their baked colour. `tools/build_textures.py` writes a companion beside each new pack, and `--means-only` regenerates it from an existing pack. PSP installation includes the companions. The PNCK and PNTX binary layouts were preserved.

## Verification

- `make -f Makefile.desktop test` passed. The main suite reported 40,346 checks, recent modules reported 489, and the audio queue reported 4. Mean-colour checks cover every material in both shipped packs and a sparse fixture with 4-bit and 8-bit tiles. The shipped companion tables match the pack-derived means.
- The desktop OpenGL test read back a PNCK v2 fixture chunk in daylight and at night. It compared sampled draws with textures disabled, mixed sampling, and companion-only draws. The largest relative luminance difference was **1.11%** with float vertices and **1.21%** with compact vertices, both below the **5%** threshold. Each average RGB channel also stayed within two byte values.
- `make` built `EBOOT.PBP`. The SDK emitted its large-memory notice and an import stub ordering warning that also occurred on the baseline build. PSP verification was limited to cross-compilation and packaging.
- The full desktop build and 25 Python format and texture tests passed. The corrupt-data suite passed 215,670 variants under UBSan and guard pages, including 17,049 PNTX variants.
