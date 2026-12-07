# Flight ground

The flight renderer uses the existing PNWM triangles with cached vertex colours. Land blends between green temperate and tropical bands, tan subtropical bands, and pale polar ice. One blue plane fills the ocean and inland water cutouts, and the coastlines retain their own contrasting linework. The flight samples the existing daylight model along the route and uses its fog colour for both distance haze and the sky gradient at the horizon. PNWM has no population layer, so the flight has no city-light overlay.

The shipped world map was rebaked from the available cached Natural Earth 1:50m sources with major lakes cut out of the land mesh. The new binary is 297,908 bytes against the existing 300,000-byte cap and uses the same PNWM v2 layout. The 1:110m download returned a proxy 403, and the escalation attempt was rejected with an approval request failure. [Natural Earth physical vectors](https://www.naturalearthdata.com/downloads/50m-physical-vectors/)

The ground pass uses no textures or per-frame heap allocation. It clips a single ocean quad, uses its footprint to restrict cell culling, and batches contiguous far cells from the cached mesh. The desktop and PSP builds share ground geometry, vertex colours, and fog parameters.

## Verification

- `make -f Makefile.desktop test` passed. The main suite passed 40,353 checks, recent modules passed 290, and the audio queue passed 4. The ground lookup checks mid-Pacific water, Lake Superior water, green land in central Kansas, longitude wrapping, tan Sahara land, and Antarctic ice tint.
- `make -f Makefile.desktop autotest` built the desktop application and passed its headless flight and input smoke tests.
- The two tests in `tools/tests/test_world.py` passed, covering lake subtraction from a synthetic input and structural checks on the shipped PNWM.
- `make` produced `EBOOT.PBP`. The SDK reported that import stubs were out of order during fixup. A clean build of the baseline reproduced the same warning.
- A desktop CPU harness exercised ground submission from six cruise viewpoints, including the date line. It checked the submitted surface under each sample point. The largest sampled submission was 36 draws and 3,031 vertices. The longest sampled mean was 0.005 ms with stubbed draw calls, which excludes graphics driver and GE time.
- Desktop image capture was blocked by the lack of an SDL display and an offscreen OpenGL context. Pixel parity and the 1.5 ms PSP target remain unverified on hardware.
- Git could read the current branch, `codex/flight-ground`, but staging failed because the sandbox denied access to the shared worktree index lock. The escalation attempt was rejected with an approval request failure. The changes remain in the worktree.
