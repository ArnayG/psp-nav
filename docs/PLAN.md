# PSP Nav: OSM map with a GPS-synced 3D Stanford ("TP in")

## Context
The user is getting a PSP-3000 and will install the ARK-4 custom firmware. **GPSemu** (github.com/RegularRabbit05/GPSemu, MIT) is a PSP plugin that stands in for Sony's USB GPS driver (`sceUsbGps*`). It takes the position from a phone over the phone's Wi-Fi hotspot, using TCP on port 52380 with a 244-byte packed `Pck` struct. The phone side is an Android companion app. This means any homebrew that calls the standard `sceUsbGps` API gets live phone GPS.

The goal is a custom homebrew app (EBOOT.PBP) with two modes:
1. **2D map mode**: an offline OpenStreetMap vector map, starting with Palo Alto, showing a GPS dot, heading, and custom landmarks the user edits in a JSON file.
2. **3D campus mode**: inside the Stanford zone, press a button to "TP in" to a walkable 3D Stanford in the style of stanfordsimulator.com. You spawn at your real GPS position facing your real heading. Your avatar keeps following you as you walk, and a toggle switches to free roam with the analog stick.

Constraints:
- stanfordsimulator.com is Three.js/WebGL, and the PSP can't run it. Its repo also has **no license**, so we copy none of its code or models.
- We rebuild the campus from the same open data: OSM (ODbL) and USGS 3DEP LiDAR/DEM (public domain). The landmark models will be our own.
- The app gets its own name and branding, not "Stanford Simulator".
- Everything must scale: more 2D regions and more 3D zones later without rewrites.

## Approach

### Stack
- **C + pspdev toolchain** (`psp-gcc`, pspsdk, `build.mak` producing EBOOT.PBP). Rendering goes directly through **sceGu** for performance.
- **Desktop build (macOS, SDL2 + OpenGL 1.x)** through a thin platform layer. We can develop and test before the PSP arrives, because GU maps almost 1:1 to fixed-function GL.
- **PPSSPP** (`brew install --cask ppsspp`) runs the real EBOOT.
- **Python data pipeline** (`tools/`) runs on the Mac and bakes everything into compact, versioned binary files for the Memory Stick.

### Project layout (repo root)
```
src/
  main.c               app loop + mode state machine (MAP <-> CAMPUS3D)
  platform/            plat.h; psp/ (gu, ctrl, file, gps) and desktop/ (sdl, gl, sim)
  core/geo.c           WGS84 <-> Web Mercator tile coords; <-> zone-local ENU metres
  core/smooth.c        GPS filter (Kalman/low-pass, heading from azimuth when moving)
  gps/                 gps.h interface: usbgps backend (GPSemu / real GPS-290), sim backend (GPX replay, stick-driven)
  map2d/               tile cache + streaming loader, vector tile renderer, labels, landmark pins, list/go-to arrow
  world3d/             chunk streamer, frustum culling, fog, terrain/building/landmark mesh draw, avatar + camera
  ui/                  font (bitmap), HUD, menus, OSM attribution
  data/                binary format readers (shared header: magic, version, flags)
tools/                 Python pipeline (pytest-tested)
  regions.yaml         config-driven: regions (2D bbox + zoom range) and zones (3D polygon, origin, chunk size)
  fetch_osm.py         Geofabrik NorCal .pbf -> osmium clip to bbox (no Overpass bulk scraping)
  build_tiles.py       OSM -> layered vector tile pyramid (roads by class, water, parks, buildings, labels), quantized
  fetch_dem.py         USGS 3DEP 1 m DEM + DSM for the zone
  build_zone.py        terrain grid + extruded buildings (heights: LiDAR DSM-DTM, fallback OSM height/levels),
                       earcut roofs, paths, trees -> chunked GU-ready meshes (pre-interleaved vertex format)
  models/              hand-made low-poly landmarks (Hoover Tower, MemChu, Quad arcades, Oval) as OBJ -> converter
  pack.py              writes the data/ tree + manifest.json
data/  (copied to ms0:/PSP/GAME/PSPNAV/data/)
  manifest.json        lists regions and zones, format versions
  regions/paloalto/    tiles/z/x/y.vt + index
  zones/stanford/      zone.json (origin, polygon, chunk grid), chunks/cx_cz.msh, models/*.msh
  landmarks.json       user-editable POIs: name, lat, lon, category, icon, note, show3d
  config.ini           gps backend, units, smoothing, controls
```

### Scalability decisions
- **Regions and zones are data, not code.** The app reads `manifest.json`. To add a city or the whole Bay Area, add a region to `regions.yaml` and re-run the pipeline. Another 3D campus is a new zone entry.
- **Streamed tile pyramid and 3D chunk grid** (128 m chunks) with an LRU cache. Memory use stays flat no matter how big the coverage gets, and only what's near the camera is loaded.
- **Versioned binary headers.** Format changes don't silently break old data, and readers reject mismatched versions with a clear message.
- **Every zone uses one coordinate convention:** a local equirectangular projection around the zone origin, in metres (+x east, +z south). For Stanford the origin is the Main Quad, about 37.4274, -122.1702. The same math drives the GPS-to-3D spawn and the 2D map overlay.

### GPS integration
- Load the USB GPS driver modules (`sceUtilityLoadUsbModule(PSP_USB_MODULE_GPS)`, then `sceUsbStart` for the bus and GPS drivers). GPSemu only hooks once `sceUSBGps_Driver` starts. Then call `sceUsbGpsOpen`, and `sceUsbGpsGetData` every frame. **Verify the exact start sequence** against existing GPS homebrew; it should work unchanged with a real GPS-290.
- Data struct: mirror GPSemu's `include/gps.h` (`lat`, `lon`, `alt`, `kms`, `azi`, `hdop`, sat list).
- The smoothing filter handles noise (GPSemu polls every 200 ms, and phone fixes are off by ±5–10 m). Heading only comes from `azi` above walking speed; otherwise the last heading is kept.

### Modes and controls
- **Map:** analog stick pans; L/R zoom; X recenters on GPS; △ opens the landmark list, where picking one shows a distance and a direction arrow. When the GPS fix is inside a 3D zone polygon, a "△ hold: TP to campus" prompt appears.
- **Campus 3D:** spawn at your GPS position projected into the zone, snapped to terrain height, yaw = heading. **Live-sync** (default) puts the avatar on the filtered GPS position. SELECT toggles **free roam** (stick walks, R sprints) and pressing it again re-syncs. The camera is third-person with a first-person toggle. Custom landmarks appear as floating billboards with names. START opens a menu that can go back to the map.
- Performance target is 30 fps:
  - fog plus a roughly 250 m far plane
  - per-chunk frustum culling
  - precompiled GU display lists per chunk
  - 16-bit framebuffers within the 2 MB of VRAM
  - `MEMSIZE=1` for the extended 64 MB on the PSP-3000

### Milestones
1. Toolchain install (pspdev macOS release, SDL2, PPSSPP). Skeleton app that builds both an EBOOT and a desktop binary, with input, font, GPS interface and sim backend.
2. 2D pipeline for Palo Alto, the tile renderer, landmarks.json pins, list and go-to.
3. Zone pipeline for Stanford: terrain, extruded buildings, paths, trees. Chunked 3D renderer.
4. TP flow, live-sync and free roam, smoothing, avatar and camera.
5. Hand-built landmark models, HUD polish, OSM attribution screen, packaging, README with install steps (ARK-4 + GPSemu + this app).

## Coexistence with other games and homebrew
- This app is an ordinary homebrew EBOOT in `ms0:/PSP/GAME/PSPNAV/`. It changes nothing system-wide and installs no plugin of its own.
- GPSemu only does anything when a title loads the USB GPS driver, so it can stay enabled globally in `PLUGINS.TXT`. Other GPS titles, such as Go!Explore, get phone GPS too.
- The README will cover the PSP-3000 setup: ARK-4 plus Infinity 2, so the CFW persists across reboots, and GPSemu.

## Risks and notes
- **GPSemu's phone app is Android-only.** iOS is listed as "soon". With an iPhone, the fallback is a Sony GPS-290 receiver, and our code supports both through the same API.
- GPSemu itself may have a startup stall. Its loop calls `recv` before sending its first `\n`, which I spotted reading the code and haven't tested. Our app doesn't depend on that detail, but it may need a GPSemu fix or report.
- OSM data needs on-screen "© OpenStreetMap contributors" attribution. If the data files are ever shared publicly, they fall under ODbL share-alike.
- Optional: ask Matthew Yu (the stanford-simulator author) for permission if we later want to reuse any of his assets. The plan doesn't need it.

## Verification
- `pytest tools/` covers the projection round-trips, tile encode/decode, chunk bounds and the earcut output.
- Desktop build with the **GPX-replay sim**: replay a walk from Palo Alto into campus and check the map follows, the TP prompt appears at the zone edge, the 3D spawn matches the real spot (compare against known building corners), live-sync tracks, and free roam and re-sync work.
- Run the EBOOT in **PPSSPP** with the FPS overlay at the densest views (Main Quad, the view from Hoover) to confirm about 30 fps and stable memory.
- On the real PSP: ARK-4, GPSemu in `SEPLUGINS`, phone hotspot. Check a live outdoor walk on campus.
