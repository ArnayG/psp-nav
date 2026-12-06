# PSP Nav: the app

This document covers the C application in `src/`: how it is put together, the controls, how to build, run and install it, and how to add landmarks. The binary data it reads is specified in [FORMATS.md](FORMATS.md), and the overall design is in [PLAN.md](PLAN.md).

## Architecture

```
src/
  main.c              argument parsing, data-dir resolution, config, GPS start, mode state machine, main loop
  app.{h,c}           global App state; manifest/region/zone/landmark loading; landmarks.json saving;
                      distance formatting; runtime GPS-source switching (saved to config.ini)
  platform/plat.h     one platform API: init, frame, time, input, files, rendering
    psp/              sceGu/sceGum renderer, sceCtrl input, sceIo files, HOME exit callback
    desktop/          SDL2 window + legacy OpenGL 2.1 (offscreen FBO, PNG screenshots)
  core/
    geo.{h,c}         Web Mercator tiles, zone-local projection, distance/bearing, point-in-polygon
    mat.{h,c}         column-major 4x4 matrices, frustum planes, AABB test, projection to screen
    json.{h,c}        small in-place DOM JSON parser (own code)
    config.{h,c}      config.ini reader + single-key rewriter (keeps comments)
    smooth.{h,c}      GPS filter: per-axis constant-velocity Kalman (position + velocity) in local metres,
                      HDOP-based noise, heading hold < 2 km/h; smooth_tick() extrapolates every frame
  data/
    formats.h         C mirror of the v1 binary formats (size-asserted)
    pak.{h,c}         PNPK pack reader (index once, binary search, blobs on demand), tile/chunk
                      validation and iteration, heightfield loading + bilinear sampling
  gps/
    gps.{h,c}         GPS interface + dispatcher (5 Hz polling, status text); backends:
    gps_usb_psp.c     sceUsbGps (GPSemu or a real GPS-290), PSP only
    gps_usb_stub.c    desktop stand-in ("USB GPS not available on desktop")
    gps_sim.c         GPX replay at walking speed, looping, interpolated, slight drifting noise
                      (the 'fixed' manual backend lives in gps.c)
  ui/
    palette.h         every colour in one place (map palette + cardinal red UI accents)
    draw2d.{h,c}      batched 2D triangles/lines/circles/rings/arrows + 8x8 bitmap text
    ui.{h,c}          status bar, compass, go-to badge, prompts, toasts/error banner, list menu
  map2d/
    tilecache.{h,c}   tile blobs -> meshes in tile units; area triangles clipped to the tile square;
                      road/waterway quads rebuilt per half-zoom bucket; labels; LRU, 7-8 MB budget
    map.{h,c}         2D map mode: view, input, draw, labels with collision, GPS dot, landmarks,
                      landmark list, go-to target, pin dropping, TP prompt, START menu
  world3d/
    chunks.{h,c}      chunk streaming from chunks.pak with an LRU cache (~10 MB); collider roof heights
                      (top_dm, or the building vertices on the footprint corners when top_dm = 0);
                      grapple anchors at landmark tops and treetops, found once per chunk load
    phys.{h,c}        free-roam physics at a fixed 1/60 s step: walk, bike, grapple (pure C, unit-tested)
    avatar.{h,c}      procedural low-poly avatar (walk / ride / hang / fall poses) and bike
    world.{h,c}       3D campus mode: spawn, live-sync / free roam, gear, camera, grapple aim, rope, sky,
                      landmarks, HUD, menu
  travel/
    tmath.{h,c}       great-circle interpolation, region choice by bbox, airport table, flight timeline
    travel.{h,c}      START > Travel picker; plane flight cutscene over data/world/conus.bin
  third_party/font8x8 public-domain 8x8 font by Daniel Hepper (see its README)
```

**Modes.** `main.c` switches between `MODE_MAP` (`map_update`/`map_draw`) and `MODE_CAMPUS` (`world_enter`/`world_update`/`world_draw`/`world_leave`). The map returns `MAP_TP` after you hold △ for 0.7 s inside a zone polygon. The world returns `WORLD_TO_MAP` from its menu. Leaving campus frees the chunk cache and the heightfield. Both menus have **Travel...** (`MAP_TRAVEL` / `WORLD_TRAVEL`), which opens the travel picker; picking a zone switches to `MODE_TRAVEL` (the flight) and then enters the zone (see "Travel" below).

**Regions and zones.** Any number of regions and zones (manifest.json). The map draws the tiles of every region in view, starts over the region holding the GPS fix, and the status bar names the zone (if the view centre or the followed fix is in one) and the region at the view centre (the nearest region when outside all of them); the OSM attribution follows that region. TP works in whichever zone polygon holds the fix. Zones link to regions by zone.json `region`, else by the region bbox holding the zone origin.

**Rendering.** Everything is triangles in the 16-byte `Vertex {u32 abgr; float x,y,z}` format: `GU_COLOR_8888|GU_VERTEX_32BITF` on the PSP, `GL_C4UB_V3F` on desktop. Text uses a 128x64 font texture and `TVertex` (`GU_TEXTURE_32BITF|...` / `GL_T2F_C4UB_V3F`).
- Cached meshes (tiles, chunks) are drawn in place with `R_PERSIST`. They are D-cache flushed after they are built.
- Per-frame 2D geometry is copied into display-list memory on the PSP.
- Caches never evict anything that was drawn in the current frame.
- Map tiles are drawn with one model matrix per tile, so panning and zooming cost no CPU work per vertex.
- Road quads are only rebuilt when the zoom crosses a half-level bucket.

**Data directory.**
- **PSP:** the app looks for data next to the EBOOT, using `argv[0]` (for example `ms0:/PSP/GAME/PSPNAV/EBOOT.PBP` gives `ms0:/PSP/GAME/PSPNAV/data/`). It uses that folder if it holds `config.ini` or `manifest.json`. Otherwise it falls back to `ms0:/PSP/GAME/PSPNAV/data/`. This works on a real Memory Stick, and in PPSSPP whether the game is launched from its memstick or from an arbitrary host folder.
- **Desktop:** `--data DIR`, else `<exe dir>/data/`, else `./data/`.
- **Missing data:** when data is missing, the red error banner names the full resolved path.

All file IO on the PSP goes through plain `sceIoOpen/sceIoLseek/sceIoRead/sceIoWrite`, which PPSSPP emulates.

**GPS sources.** `config.ini [gps] backend = usb | sim | fixed`. All three backends are compiled into both the PSP and desktop builds. On desktop, `usb` simply reports "not available".
- You can switch at runtime from the START menu in either mode with **GPS source: USB / Sim / Manual**. Each press of ✕ cycles to the next source, and the choice is saved back to `config.ini`.
- If the USB driver fails to start, the status bar says **"No GPS: START > GPS source"** and the app keeps running. This is expected in PPSSPP unless its GPS emulation works. The reason is logged.
- USB start sequence:
  1. `sceUtilityLoadUsbModule(ACC)`, then `(GPS)`.
  2. `sceUsbStart` for the bus, ACC and GPS drivers.
  3. `sceUsbGpsOpen`, then polling of `GetState`/`GetData` at 5 Hz or less.
  4. Shutdown undoes the steps that succeeded, in reverse order.

## Controls

### PSP

| Button | Map mode | Campus mode (all gear) |
|---|---|---|
| Analog stick | pan (stops following) | see the gear tables below |
| L / R | zoom out / in (fractional) | see the gear tables below |
| D-pad | moves the position when GPS source = Manual | ←/→ orbit the camera; ↑ tilts the view up toward the horizon/sky, ↓ looks further down (third person: −10° to 60° below the horizon) |
| ✕ | recenter on GPS and follow | jump (see gear); menu: select |
| △ | tap: landmark list. Hold 0.7 s inside a zone: TP into campus. Hold outside every zone: a toast says how far campus is | third / first person |
| □ | drop a pin at the GPS position ("Pin N", saved to landmarks.json) | gear: Walk → Bike → Grapple → Walk |
| ○ | close list / menu | close menu |
| SELECT | - | toggle live-sync / free roam (back to live = re-sync, gear back to Walk) |
| START | menu: Resume / Travel... / GPS source / Units / Quit | menu: Back to map / Re-sync / Camera / GPS source / Travel... / Quit |
| HOME | exit (standard exit dialog) | exit |

The landmark list groups entries in tabs: **Homes** (category `home`, from `data/private/landmarks.json`), **Universities** (`data/universities.json`, school-colour mortarboard markers) and **Landmarks** (everything else). L/R switches tabs (empty ones are skipped; it opens on the tab of the nearest entry), ↑/↓ moves (hold to repeat), ←/→ pages, and each row shows the name, the "where" text (or the note) and the distance, nearest first. ✕ sets the **go-to target** (while one is set, the first row of each tab clears it), and ○ or △ closes. The target appears as a dashed red line on the map. A badge in the top right shows an arrow, the name and the distance (feet/miles or metres/km, from `[ui] units`). Within 12 m you get "Arrived". The list and menus are drawn fully opaque.

### Campus gear

□ cycles the gear. A toast names it, and a badge in the bottom left shows the gear icon and label (plus the speed on the bike). The hint bar at the bottom changes with the gear. Picking **Bike** or **Grapple** switches to free roam, because live GPS sync can't ride a bike. SELECT goes back to live GPS and resets the gear to Walk. Live sync only ever uses Walk.

**Walk** (live or free roam)

| Button | Action |
|---|---|
| Stick | walk relative to the camera (free roam) |
| R (held) | sprint |
| ✕ | jump |
| L + stick | orbit the camera instead of walking |

**Bike** (free roam)

| Button | Action |
|---|---|
| Stick ↑ | pedal (accelerate to about 9 m/s) |
| Stick ↓ | brake, then slowly reverse (up to 2.5 m/s) |
| Stick ←/→ | steer; the turn rate falls as speed rises, and the rider leans into turns |
| R (held) | sprint pedal (about 13 m/s) |
| ✕ | small hop |
| L + stick | orbit the camera |

Slopes from the heightfield slow you uphill and speed you up downhill. Hitting a wall slides you along it and costs speed. The camera trails behind, widens its FOV and pulls back a little with speed, and swings behind the direction of travel 1.2 s after you last orbited it. △ first person works on the bike too.

**Grapple** (free roam)

| Button | Action |
|---|---|
| (aim) | an auto-aim reticle marks the best anchor ahead of the camera (up to `grapple_range`, 70 m): roof corners and long roof edges, landmark tops (Hoover Tower), treetops. It is dim in the middle of the screen when there is no target |
| R (hold) | fire and attach. The line reels in quickly so the swing clears the ground, then you swing as a pendulum |
| Stick (attached) | pump and steer the swing |
| Stick (on the ground / in the air) | run / a little air control |
| L (held, attached) | reel the line in. Reeled all the way in, you climb over the edge onto the roof |
| release R | let go and fly ballistically, keeping your momentum |
| ✕ | on the ground: jump. In the air: zip straight to the anchor (the current line, or the reticle's target) and pop up over the edge |

You land on terrain or on **roofs**, and you can walk around on a roof. Walking off a roof edge drops you. Touching a wall while swinging or flying stops the motion into the wall and slides you along it. The line is a thin camera-facing strip of triangles. In flight, the camera follows the direction of travel. It is smoothed and kept out of buildings.

### Desktop keyboard (and game controller)

| Key | PSP button | Controller |
|---|---|---|
| W A S D | analog stick | left stick |
| Arrow keys | D-pad | D-pad |
| K or Space | ✕ | A |
| L | ○ | B |
| J | □ | X |
| I | △ | Y |
| Q / E | L / R | LB / RB |
| Enter | START | Start |
| Backspace or Tab | SELECT | Back |
| T F G H | move the Manual GPS position (desktop only) | - |
| Esc | quit | - |

The first SDL game controller found is used, and hot-plugging works.

## Building

### PSP (EBOOT.PBP)

The toolchain lives in the repo at `toolchain/pspdev` (gitignored). The Makefile defaults `PSPDEV` to `$(CURDIR)/toolchain/pspdev` and puts its `bin/` on `PATH` itself, so this is enough:

```sh
make                 # -> EBOOT.PBP, title "PSP Nav", icon assets/ICON0.PNG
make clean
```

To use a toolchain elsewhere, set `PSPDEV=/path/to/pspdev` in the environment. The build uses extended memory (64 MB on the PSP-3000); see the comment in the `Makefile`.

### Desktop (macOS / Linux)

Requires SDL2 (`brew install sdl2`) and system OpenGL.

```sh
make -f Makefile.desktop           # -> build/pspnav-desktop
make -f Makefile.desktop test      # unit tests (generates build/testdata, also validates data/ if present)
```

Both builds compile without warnings under `-Wall`.

## Running on desktop

```sh
./build/pspnav-desktop                       # uses ./data
./build/pspnav-desktop --data data-test      # synthetic data from tools/make_testdata.py
```

| Flag | Meaning |
|---|---|
| `--data DIR` | data directory |
| `--gps usb\|sim\|fixed` | override `[gps] backend` |
| `--mode map\|campus` | start mode (campus enters the first zone) |
| `--latlon LAT,LON` | map centre and Manual GPS position |
| `--zoom Z` | map zoom |
| `--spawn X,Z,YAW` | campus spawn in zone metres / degrees |
| `--sim-time S`, `--sim-speed MPS` | start offset into the GPX / replay speed (`[gps] sim_start` sets the offset on the PSP) |
| `--zone ID` | start in that zone: live at the GPS fix if it is inside, else free roam at its `home` facing the house |
| `--travel ID` | start with the flight to that zone (from the region the map opens over) |
| `--hold BUTTON:F0:F1` | hold a button from frame F0 to F1 (cross, circle, square, triangle, l, r, start, select, up, down, left, right), repeatable |
| `--stick X,Y:F0:F1` | hold the analog stick at X,Y (−1..1, +x right, +y down, so `0,-1` is "up") from frame F0 to F1, repeatable |
| `--frames N` | quit after N frames (and run at a fixed 1/60 s timestep) |
| `--screenshot out.png` | save the last frame as PNG (at window scale) |
| `--scale N`, `--hidden` | window scale / don't show the window |

Examples:
```sh
# map over downtown Palo Alto
./build/pspnav-desktop --gps fixed --latlon 37.4450,-122.1610 --zoom 16.5 --frames 30 --screenshot map.png --hidden
# sim walk reaches the Main Quad: TP prompt, then hold triangle to TP in
./build/pspnav-desktop --gps sim --sim-time 1700 --zoom 16 --hold triangle:20:200 --frames 150 --screenshot tp.png --hidden
# flight frames (test data: SFO -> the synthetic private "testhome") and the arrival at the home
./build/pspnav-desktop --data data-test --gps fixed --travel testhome --frames 400 --screenshot cruise.png --hidden
./build/pspnav-desktop --data data-test --gps fixed --travel testhome --frames 1010 --screenshot arrival.png --hidden
# campus at a spawn
./build/pspnav-desktop --mode campus --spawn 0,30,0 --frames 60 --screenshot campus.png --hidden
# bike: square once, pedal up the road, sprint from frame 100
./build/pspnav-desktop --gps fixed --mode campus --spawn 178,-125,5 --hold square:5:6 --stick 0,-1:10:240 \
  --hold r:100:240 --frames 240 --screenshot bike.png --hidden
# grapple: square twice, swing at a roof edge, release, mid-air zip, land on the roof, walk on it
./build/pspnav-desktop --gps fixed --mode campus --spawn 210,-108,160 --hold square:5:6 --hold square:10:11 \
  --hold r:40:70 --stick 0,-1:40:70 --hold cross:76:77 --stick 0,-1:150:200 --frames 200 --screenshot roof.png --hidden
```

Test data: `tools/.venv/bin/python tools/make_testdata.py` writes `data-test/`, a small synthetic region and zone around the Main Quad (gitignored).

## Installing on the PSP

```sh
make install-psp PSP_ROOT=/Volumes/PSP_MS     # the mounted Memory Stick
```

This copies `EBOOT.PBP` to `PSP/GAME/PSPNAV/` and the data tree to `PSP/GAME/PSPNAV/data/`: manifest, config.ini, landmarks.json, sim/, `regions/*/{region.json,tiles.pak}` and `zones/*/{zone.json,chunks.pak,height.bin}`.

For live GPS on a PSP-3000 with ARK-4, enable the GPSemu plugin and join the phone's hotspot (see PLAN.md), or plug in a GPS-290. Then set `backend = usb`. For PPSSPP, see [EMULATOR.md](EMULATOR.md). The **Sim** source is the easiest way to try the app there.

## Verifying the EBOOT in PPSSPP (autotest)

The PSP build has a small automation hook for checking what it renders. If `autotest.txt` exists next to the EBOOT, each line is one of:

```
shot 120            # save frame 120 as shot_120.bmp next to the EBOOT
hold 128 150 220    # hold buttons (plat.h BTN_* bit mask, decimal; 128 = triangle) from frame 150 to 220
stick 0 -1 150 300  # hold the analog stick at X Y (-1..1, +y = down) from frame 150 to 300
quit 540            # exit at frame 540
```

`scripts/ppsspp-autotest.sh OUTDIR SCRIPT [--gps fixed]` does all of this: it accepts button names in `hold` lines (`hold square 5 6`, `hold r+left 40 90`), passes `stick` lines through unchanged, runs the sandboxed PPSSPP muted with the software renderer, and converts the frames to PNG. It refuses to run while another PPSSPP is open. The app logs grapple attach/release and roof landings to `log.txt`, which the script copies to `OUTDIR/app-log.txt`.

PPSSPP has to use its **software renderer**, because that is the only mode where emulated VRAM holds the rendered frame. Add `[Graphics] SoftwareRenderer = True` to an `--appendconfig` file. Example: put `autotest.txt` in `emu/memstick/PSP/GAME/PSPNAV/` with `backend = fixed` in that copy's config.ini. You then get the map with the TP prompt, the TP into campus, and free roam as BMPs. **Delete `autotest.txt` afterwards**, or normal runs will press buttons and quit by themselves. Without the file, nothing changes.

## Adding landmarks

Edit `data/landmarks.json` (it is copied to `ms0:/PSP/GAME/PSPNAV/data/landmarks.json`):

```json
{ "landmarks": [
  { "name": "Coupa Cafe", "lat": 37.42613, "lon": -122.16949, "category": "food",
    "icon": "food", "color": "#aa5500", "note": "Y2E2", "show3d": true }
] }
```

- `name`, `lat` and `lon` are required. `category`, `icon`, `color` (`#rrggbb`), `note` and `show3d` (default true) are optional.
- `icon` is one of `star`, `pin`, `food`, `book`, `flag`, `home`, `heart`.
- Pins dropped with □ are appended as "Pin 1", "Pin 2" and so on. Rename them later in the file. The app rewrites the file when you drop a pin, keeping every field it knows.
- Landmarks with `show3d` appear in campus mode as coloured beams with a name and distance.

## config.ini

The keys are documented in FORMATS.md, plus two optional ones: `[gps] fixed_lat` and `fixed_lon`, the start position for the Manual source.

Free-roam tunables live in `[game]` (all optional, metres and seconds):

| Key | Default | Meaning |
|---|---|---|
| `walk_speed`, `sprint_speed` | 1.6, 5.5 | walking / R-held running speed (Grapple gear runs at `sprint_speed`) |
| `bike_speed`, `bike_sprint` | 9, 13 | bike top speed, and with R held |
| `bike_accel`, `bike_brake` | 4, 8 | pedalling acceleration / braking deceleration (m/s²) |
| `gravity` | 14 | m/s², a bit above 9.8 so jumps and swings feel snappy |
| `jump_speed` | 5.5 | ✕ take-off speed |
| `grapple_range` | 70 | farthest anchor the reticle picks |
| `reel_speed` | 6 | L reel-in speed |
| `swing_force` | 7 | stick push while swinging (m/s²) |
| `zip_speed` | 24 | mid-air ✕ zip speed |
| `air_control` | 3 | stick push while flying (m/s²) |

Graphics and profiling keys: `[gfx] near_dist` (90 m: chunks closer than this draw their lod 1 detail), `[gfx] far_dist` (0 = zone fog_end + 20), `[gfx] adaptive` (1: shrink both under load) and `[debug] perf` (1: profiler overlay at start; L+R+SELECT toggles it anytime). See [PERF.md](PERF.md).

**Physics.** `phys.c` steps at a fixed 1/60 s. A slow frame runs several steps (at most 8), so the PSP at 30 fps behaves like the desktop at 60. Buildings are the chunk colliders: each ring is a wall below its roof height and a floor at it. A ring whose height is unknown (`top_dm = 0` and no building vertices found on its corners) is a wall of unlimited height. Horizontal motion is sub-stepped in pieces of 0.25 m or less, under the 0.6 m player radius, so nothing tunnels through a wall even at zip speed. Each frame, only colliders of loaded chunks within 48 m of the player are gathered (one copy per building). The grapple anchor search looks at the 3×3 loaded chunks around the player at 10 Hz.

**Sky.** Campus mode clears to the fog colour and draws a full-screen vertical gradient behind the scene: deep blue overhead, the zone's `sky_rgb`, then haze (`fog_rgb`) at the on-screen horizon. A ring of hazy low hills (higher to the south-west) sits just inside the far plane with no depth writes. The app rewrites single keys (`[gps] backend` from the GPS-source menu, `[ui] units` from the map menu) in place and keeps comments.

## Sim routes

`[gps] sim_gpx = auto` (the default) makes the Sim source replay `data/sim/<zone>.gpx` (`data/private/sim/<zone>.gpx` for a private zone) for the zone whose region is in view: Stanford's at start, a home zone's route after travelling there (the route starts at the zone's `home`). A file name instead pins one route. Routes come from `tools/make_sim_route.py ZONE` (or `--all`), which routes via points over the cached OSM way graph (`tools/cache/`), preferring footways and sidewalks and avoiding passages under buildings, and writes a **closed loop** with points at most 8 m apart, every one on an OSM way, so the interpolated dot never cuts through buildings and the loop never teleports. `tools/tests/test_sim_routes.py` checks every route is within 5 m of an OSM way. Stanford's loop (5.2 km, about an hour at 1.4 m/s): downtown Palo Alto along the University Ave sidewalk, Palm Drive, the Oval, the Main Quad courtyard, Hoover Tower and back; the Quad is at about `--sim-time 1700`. Zones without hand-picked via points (e.g. home zones) get an automatic loop of about 2 km from the zone `home` over streets reachable from it (private subdivision roads included).

The filter follows the walk with no lag (mean 0.3 m from the true track on the Stanford route, unit-tested), the map dot and the live-sync avatar use the extrapolated position every frame, and the dot turns grey when no sample arrived for 5 s (TP and pin drop then wait for a fresh fix).

## Travel

START > **Travel...** opens the destination picker: tabs **Homes / Universities / Campus** (L/R switches, empty groups are skipped), a scrolling list (UP/DOWN with auto-repeat, LEFT/RIGHT page) where each row shows a badge (house, school colours, star), the name, the state/country and airport code, and the distance from you ("you're here" for the zone you're in). Homes are zones with `"category": "home"` (from the private overlay), Universities come from `data/universities.json` plus zones with `"category": "university"`, Campus is every other zone. A university without a 3D campus zone is marked "map only": picking it shows its marker on the 2D map. The picker reads its entries through `dest_list()` (`src/ui/dest.c`) only. Picking a zone plays a ~15 s flight: a low-poly plane (white, cardinal fin, cheatline and winglets) takes off from the origin airport, climbs, cruises along the great-circle arc above passing clouds with a little banking, descends and touches down, over a tilted 3D map of the continental US (Natural Earth states, coasts, lakes and borders, `data/world/conus.bin`, FORMATS.md). The camera chases the plane. The HUD shows both airport codes and cities, a progress bar, the phase and altitude, miles to go and a fake ETA. ✕ or START skips. The origin is the zone you are in (campus) or the zone of the region in view (map); the same airport means no flight.

On arrival the screen fades into the destination zone in **free roam** at its `home` (outside the house, facing it; `default_spawn` when there is no home), and the 2D map recentres there. Live GPS sync only makes sense where you physically are: SELECT and Re-sync say "Live GPS unavailable (you're not here)" unless the fix is inside that zone. With the Sim source the sim switches to that zone's route, so live mode works there.

`tools/build_world.py` downloads Natural Earth (public domain) into `tools/cache/naturalearth/` and bakes the 61 KB map. On the PSP, map cells near the camera are clipped on the CPU against the near and side planes (guard band), far cells draw from the cached arrays.

## Known limitations

- PSP GE guard band:
  - Map zoom is capped at 18.5 on the PSP, so overzoomed tiles stay inside the ±2048 px range.
  - In 3D, the GE does not reliably clip triangles at the near plane. PPSSPP's software GE drew a garbage rectangle until this was handled. Chunks within 14 m of the camera are now clipped on the CPU against a plane 1 m ahead (`draw_nearclipped` in world.c). Their triangles within 40 m are also clipped against the four side planes, because a close triangle reaching far off-screen passes the ±2048 px guard band and the GE drops it (missing lawn during a low grapple swing in PPSSPP). The grapple line and the hill ring are clipped or filtered the same way. Real hardware is still unverified.
- The USB GPS start sequence has not been tested on real hardware. It matches the SDK headers and the GPSemu hooks.
- Labels are horizontal only, with no curved road names.
- A collider is a single ring with no holes. If a courtyard building's ring ever encloses its courtyard, the courtyard counts as inside the building: free roam moves you out, and the roof logic treats it as roof. The current Main Quad ring leaves the courtyard open.
- An anchor on the near edge of a roof leaves the pendulum hanging against the wall. Use ✕ (zip) or hold L (climb) to get up. Swings that release over a roof come from taller anchors: towers, trees, a taller building.
- Grapple aim has no line-of-sight test. An anchor behind a nearer building can be picked.
