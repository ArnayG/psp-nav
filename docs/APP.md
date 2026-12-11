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
    utf8.{h,c}        UTF-8 decoding + transliteration to the ASCII bitmap font (accented letters -> base)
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
    minimap.{h,c}     3D-mode minimap: region vector tiles drawn into an offscreen texture, rotated disc,
                      pins (landmarks, homes, universities, parked cars, go-to target with edge arrow)
    minimap_math.c    minimap transform, edge clamping, zoom by speed, redraw rule (unit-tested)
    lm_trigger.c      landmark popups: trigger / priority / cooldown rules (unit-tested) + campus glue
    landmark_popup.{h,c} the proximity banner at the top of the 3D view (see "Landmark popups")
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
    destinations.{h,c} destination list from manifest zones and universities.json
    travel.{h,c}      START > Travel picker and flights over data/world/world.bin
  third_party/font8x8 public-domain 8x8 font by Daniel Hepper (see its README)
```

**Modes.** `main.c` switches between `MODE_MAP` (`map_update`/`map_draw`) and `MODE_CAMPUS` (`world_enter`/`world_update`/`world_draw`/`world_leave`). The map returns `MAP_TP` after you hold △ for 0.7 s (or START > Teleport to crosshair / a recent teleport), and `MAP_BACK3D` for ○ / Back to 3D view. The world returns `WORLD_TO_MAP` from its menu and `WORLD_RETURN` for "Return to my real location" (see "Real location vs viewing"). Leaving campus frees the chunk cache and the heightfield. Both menus have **Travel...** (`MAP_TRAVEL` / `WORLD_TRAVEL`), which opens the travel picker; picking a destination switches to `MODE_TRAVEL` (the flight) and then enters its zone or the 2D map (see "Travel" below).

**Regions and zones.** Any number of regions and zones (manifest.json). The map draws the tiles of every region in view, starts over the region holding the GPS fix, and the status bar names the zone (if the view centre or the followed fix is in one) and the region at the view centre (the nearest region when outside all of them); the OSM attribution follows that region. TP enters the zone at your real position when the map follows you, else exactly the crosshair at the view centre (see "Teleport anywhere"). Zones link to regions by zone.json `region`, else by the region bbox holding the zone origin.

**Rendering.** Everything is triangles in the 16-byte `Vertex {u32 abgr; float x,y,z}` format: `GU_COLOR_8888|GU_VERTEX_32BITF` on the PSP, `GL_C4UB_V3F` on desktop. Text uses a 128x64 font texture and `TVertex` (`GU_TEXTURE_32BITF|...` / `GL_T2F_C4UB_V3F`). Strings are UTF-8 (tile labels, landmark and zone names); the font is ASCII, so `src/core/utf8.c` draws accented Latin-1 and Latin Extended-A letters as their base letter (Café -> Cafe, Zürich -> Zurich, São -> Sao, Łódź -> Lodz), expands ligatures (ß -> ss, æ -> ae, œ -> oe), drops combining accents and broken bytes, and shows `?` only for scripts with no Latin base form; `ui_fit` truncates by glyph cells at whole characters.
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
| Analog stick | pan (stops following; the crosshair marks the view centre). Hold R while panning: fine pan at 1/4 speed | see the gear tables below |
| L / R | zoom out / in (fractional; R alone zooms, R with the stick is fine pan) | see the gear tables below |
| D-pad | moves the position when GPS source = Manual | ←/→ orbit the camera; ↑ tilts the view up toward the horizon/sky, ↓ looks further down (third person: −10° to 60° below the horizon) |
| ✕ | my location: pan back to your real position and follow it (LIVE) | jump (see gear); menu: select |
| △ | tap: landmark list. Hold 0.7 s: following you on a campus, 3D at your location (LIVE); otherwise teleport to exactly the crosshair (free roam there, or "No 3D here" off every campus: see "Teleport anywhere") | third / first person; next to a parked car: get in / get out (see Driving) |
| □ | drop a pin at the GPS position ("Pin N", saved to landmarks.json) | gear: Walk → Bike → Grapple → Walk |
| ○ | back to 3D: exactly the 3D spot you opened the map from (when there is one); closes list / menu | close menu |
| SELECT | the same as ✕ (live = your real position, as in 3D) | toggle live-sync / free roam (back to live = your real position, gear back to Walk; farther than 50 m it is the labelled "Return to my real location" fade). Visiting another place it can't go live: the hint bar says START menu |
| START | menu: Resume / Back to 3D view / Return to my real location / Teleport to crosshair / Save crosshair as favorite / Recent teleports / Travel... / Display / GPS / Controls / Audio / Quit (see "START menu") | menu: Open map / Return to my real location / Travel... / Display / GPS / Controls / Audio / Quit (same sections) |
| HOME | exit (standard exit dialog) | exit |

The landmark list groups entries in tabs: **★ Favorites** (see "Favorites" below), **Homes** (category `home`, from `data/private/landmarks.json`), **Universities** (`data/universities.json`, school-colour mortarboard markers) and **Landmarks** (everything else). It opens on Favorites (with none, on the tab of the nearest entry). When the strip is too narrow, the tabs you are not on shorten to ★ / Unis. L/R switches tabs (empty ones are skipped), ↑/↓ moves (hold to repeat), ←/→ pages, and each row shows the name (with a gold ★ when it is a favourite), the "where" text (or the note) and the distance, nearest first. □ stars or unstars the highlighted entry. ✕ sets the **go-to target** (while one is set, the first row of each tab clears it), and ○ or △ closes. The target appears as a dashed red line on the map. A badge in the top right shows an arrow, the name and the distance (feet/miles or metres/km, from `[ui] units`). Within 12 m you get "Arrived". The list and menus are drawn fully opaque.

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
| ✕ | jump. While hanging on the line (R held): zip straight to the anchor and pop up over the edge. ✕ never fires the grapple on its own |

You land on terrain or on **roofs**, and you can walk around on a roof. Walking off a roof edge drops you. Touching a wall while swinging or flying stops the motion into the wall and slides you along it. The line is a thin camera-facing strip of triangles. In flight, the camera follows the direction of travel. It is smoothed and kept out of buildings.

### Swimming

Zones with a `water.bin` (docs/FORMATS.md, written by `tools/zone_water.py` from OSM: pools, ponds, lakes, rivers, fountain basins, and a home's own pool from private data) have swimmable water. Water deeper than about 1.1 m switches you to swimming in any free-roam gear: the badge shows **SWIM**, the avatar floats with its head above the surface, does a breaststroke when moving (a front crawl when sprinting) and treads water when still. From 0.3 to 1.1 m you wade: walking slows the deeper it gets and the footsteps become soft sloshes.

| Button | Action (swimming) |
|---|---|
| Stick | swim relative to the camera, about 1.2 m/s |
| R (held) | sprint (front crawl), about 2 m/s; with the Grapple gear R still fires the line |
| ✕ | next to a bank or pool deck at most 0.8 m above the water (or a pool ladder): climb out. Otherwise a short dive to about 1.5 m (never through the bottom) and back up, with an underwater tint and fog |
| △ | third / first person (the first-person eye sits just above the water) |

You also get out by swimming into the shallows of a natural shore and standing up, or by swimming into a pool ladder. Pool walls and steep banks hold you in. The grapple works from the water: fire at a target and the line lifts you out.

- **Bike:** it can't enter deep water. The front wheel stops at the edge ("Can't bike in deep water"), and wading slows it to a crawl. Falling in on the bike leaves you swimming on foot.
- **Cars:** driving the nose into deep water stops the car dead where it is (it stays on the bank; it never sinks), and you come up swimming just ahead of it with a splash and a toast.
- **Look:** the surface is a translucent overlay within about 40 m of the camera (36 m for pools and fountains), fading into the chunk's own water paint beyond. It has a gentle animated ripple (a few cm of swell and a moving shimmer). Rivers are darker, with bands drifting downstream. Pools are turquoise, and lit pools glow at night. Lake Lagunita holds water from December to April.
- **Sounds:** a quiet splash going in, climbing out and diving, and soft strokes while swimming. They're kept as quiet as the 30 % footsteps.
- **NPCs:** walkers and cyclists never path into water (`zone_nav.py`).

### Driving

Some zones have drivable cars parked at cool spots (zone.json `vehicles`, see FORMATS.md): the Stanford Oval, Hoover Tower and the Main Quad entrance, one near the arrival point of every university campus, and the cars at a home (private data). Cars are never spawned. Walk up to one: within about 3 m a **"△ get in"** prompt appears. △ gets in: the avatar walks to the driver's door (around the nose or tail from the far side), the door swings open, the avatar sits in and the door shuts, about 0.8 s at the door plus up to 0.45 s of walking; △ again skips to the end (in live GPS mode the app switches to free roam, since you can't drive at your real position). The camera eases from the walking boom to the car's chase boom without a cut. △ while driving gets out the same way in reverse (door opens, the avatar rises out and stands beside the door; the door shuts behind you), once you are below about 10 km/h ("Slow down to get out" otherwise, "No room to get out here" against a wall). The gear (Bike/Grapple), SELECT live sync and the first-person view are off while driving.

| Button | Action |
|---|---|
| Stick ←/→ (or d-pad ←/→) | steer; the steering wheel turns progressively and the lock shrinks with speed |
| ✕ (or R; or stick ↑) | throttle |
| □ (or L; or stick ↓) | brake; held at a standstill it engages reverse |
| L + stick | orbit the chase camera |
| ○ | handbrake: arcade style. Pulled while moving and steering, the rear grip collapses and the car snaps round (a tap at 30–50 mph turns it 45–90°, held at full lock it spins right round). Hold it with counter-steer to drift; on release the rear grips again over about 0.3 s. Below a walking pace it just stops the car. Tyres screech and leave skid marks |
| △ | get out |
| START | menu |

✕/□ follow the PSP racing-game convention (✕ = go), and R/L do the same for players who prefer the shoulders. Each model drives from its own profile in `data/models/vehicles.yaml` (exported to `vehicles.json` by `tools/build_models.py`): engine torque curve, gearbox with automatic shifts, mass, grip, brakes, steering lock and body roll. The **Mercedes 190D** is slow and soft with long gears and a diesel clatter; the **Teslas** pull hard from a standstill (instant torque) with a quiet electric whine; the **Corvette C6** launches hard, its V8 rises through six gears, and the rear steps out on throttle or the handbrake into a long, catchable drift. Engine sounds are procedural loops (`SFX_ENGINE_V8`, `_DIESEL`, `_ELECTRIC`) pitched by rpm.

The chase camera sits behind the car, pulls back a little and widens its FOV with speed (per model: the Corvette the most, with a launch kick), shakes slightly at very high speed and after a crash, and is kept out of walls like the walking camera. Above a model's streak speed thin speed lines race past the edges of the view. The HUD badge shows **DRIVE**, the gear (1-6, D, or R), a rev bar and the speed in mph or km/h (`[ui] units`). Cars collide with buildings, props and each other, climb slopes up to about 28 degrees, and you can stand on a parked car's roof. A car stays where you leave it for the rest of the visit; leaving the zone (or restarting) puts every car back at its spot, so there are never duplicates.

### Hoops

Every basketball hoop in a zone can host a minigame: the driveway hoops of suburban zones (zone.json `hoops`, written by the zone builder) and a home's own hoop (private data). Walk onto the court and a **"△ shoot hoops"** prompt appears within about 4 m (a car's "get in" prompt wins if both are in range). △ starts the game: the camera moves behind the shooter, facing the hoop, and the HUD becomes the game overlay (mode, score, streak and best, the shot distance and a power meter). ○ leaves and you are back on foot where you stood.

| Button | Action |
|---|---|
| Stick ←/→ | aim left/right (the court line turns green when you're dead on) |
| L + stick | move around the court (1.3–9.5 m from the rim, always in front of the board) |
| ✕ hold / release | charge the power meter (it rises and falls), release in the green band |
| □ | next mode: shoot-around → 60 s challenge → HORSE vs CPU |
| ○ | leave |

The arc is picked from the distance, so only the timing matters. The green band is forgiving: anywhere in it goes in from any spot on the court. Outside it, the shot comes up short (front rim) or long (back rim or off the board).

- **Shoot-around:** makes/attempts and your streak. The best streak is saved.
- **60 s challenge:** the clock starts with your first shot. 2 points inside 6 m, 3 beyond (a dashed arc marks the line). A shot in the air at the buzzer still counts. The end screen shows your score and your best.
- **HORSE vs CPU:** make a shot and the CPU has to match it from your spot. When the CPU sets a shot and makes it, you're moved to its spot and must match (a yellow cross marks it). A miss on a match earns a letter, and the first to spell HORSE loses. Your win-loss record is saved.

Best scores live in `data/user/minigames.json` (per user, git-ignored).

The ball physics (`src/world3d/hoops.c`, unit-tested) are a real gravity arc with sub-steps of at most 2 cm, so the ball can't tunnel through anything:
- the rim is a torus (exact closest point on the rim circle)
- the backboard is a thin box, and the pole a cylinder
- on the court the ball bounces and then rolls
- below the rim, a soft net funnel drags the ball

A basket counts when the ball's centre drops through the rim plane inside the rim. It's a **SWISH** if it touched neither rim nor board. After a make or a miss the ball rolls back to the next shooter. Sounds: `SFX_RIM_CLANK`, `SFX_BALL_BOUNCE` (board, pole and court) and `SFX_SWISH`. Pop text: SWISH, +2 / +3, RIMMED OUT, BRICK, AIR BALL.

### Minimap

In campus mode a round minimap sits in the top right corner (68 px across) in place of the old compass. It shows the zone's 2D map data, the same region tiles as map mode: roads with casings, footways in white, paths, cycleways, buildings, water and parks. It is **heading-up**: the map turns with the camera, so what is ahead on screen is up on the disc. Your arrow stays in the centre and points the way you (or your car) face, and a soft white wedge shows where the camera looks. The red **N** rides the rim on the north side. START > **Minimap** cycles Heading-up → North-up → Off (Off brings back the compass) and saves `[ui] minimap = on | northup | off` to config.ini.

Pins: landmarks (their usual icons and colours), universities (school-colour mortarboards), homes (a house; a home within 3 km that is off the disc stays as a small house on the rim) and parked drivable cars (a small blue car turned to the way it is parked). The car you are driving is the arrow. The go-to target gets a pulsing red ring, and when it is off the disc a red arrow on the rim points at it. The pill under the disc says **LIVE** (green, live GPS), **FREE** (free roam on the campus you are really on) or **VISIT** (violet: you are really somewhere else). In free roam your real position is a GPS-blue dot on the disc, or a blue arrow on the rim when it is off the disc, and a blue "You 850 ft" chip under the pill points at it ("You: Stanford Campus" or "You: 340 mi away" while visiting).

The view covers 150 m around you on foot and widens smoothly with speed: about 240 m on the bike at full sprint and up to 420 m in a fast car. It eases back when you slow down.

How it is drawn: the map is rendered north-up into a 128×128 offscreen texture (PSP: 64 KB of VRAM after the depth buffer; desktop: a GL texture behind an FBO) that covers 1.3× the visible radius. Each frame the disc is a 32-segment textured fan whose UVs are rotated by the camera heading and shifted by your offset from the texture centre, so turning and moving cost nothing. The texture is only redrawn once you are more than 0.2× the radius from its centre or the zoom changed by more than about 10% (about every 30 m on foot, and every 2–3 s at car speed). The minimap keeps its own small tile cache (2 MB on the PSP) with minimap line styling: roads 1.35× wider, paths 1.9× wider, minor classes shown 1.5 zoom levels earlier than on the map, buildings a little darker, footways white. It reads at most one tile per frame on the PSP. The region's tile pak is shared with map mode (`map_region_pak`). The perf overlay shows its CPU time as `mm` (log lines: `mmap avg (max)`).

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
| `--travel ID` | start with the flight to that zone or university from the map opening position |
| `--map-goto LAT,LON:F` | at frame F (in map mode) put the map crosshair on LAT,LON (stops following), up to 4 times |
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
- Curated, tiered sets per zone (Stanford: ~94 places) live in `data/landmarks/<zone>.json`, built by
  `tools/build_landmarks.py ZONE` from `tools/landmarks/<zone>.json` (FORMATS.md). To add a place, add an entry
  there with its OSM ref (`"osm": "w232805688"`, from the cached extract), short name, category, tier, radius
  and blurb, and rerun the builder. `tools/tests/test_build_landmarks.py` checks the set.

### Landmark popups

In campus mode, walking, biking or driving into a landmark's radius slides a banner in at the top of the 3D view
(150 ms, from under the status bar; left of the minimap): the category icon, the short name in bold (MemChu,
FloMo; tier 1 in its category colour), the full name when it differs, and the blurb over up to two lines. It
stays 4 s (2.5 s while driving faster than 12 m/s) and fades out. Tier 3 places get a one-line toast instead.
A home landmark (category `home`) pops a **Home** banner with the home's name.

- One banner at a time. With several in range the lowest tier wins, then the smallest distance / radius (so
  MemChu beats the Quad when you stand at the church door). At most one more waits; it is dropped if you have
  walked out of it by the time the current banner ends. There is a 0.8 s gap between banners.
- Cooldown: a place that popped re-arms only after you leave its radius (by 25 % + 5 m, so jitter on the edge
  doesn't count) and either 5 minutes pass or you go 300 m beyond its radius.
- Nothing triggers in grapple flight, in the hoops minigame or with a menu or overlay open; the banner
  is hidden while the START menu is open.
- START > Display > **Landmark popups**: All (tiers 1-3), Major only (tier 1 and homes), Off.
- General: every zone's landmarks with `tier` + `radius` take part (`data/landmarks/<zone>.json`, or the tier
  fields on any `landmarks.json` entry), so other campuses and homes only need data.
- The 2D map thins pins by zoom: tier 1 always, tier 2 from zoom 15.6, tier 3 from 17 (labels a little later,
  major labels placed first; the go-to target always shows). The minimap shows tiers 1-2. In 3D, floating labels
  show tier 1 within 700 m and tier 2 within 160 m, and beams only for tier 1 and your own pins; landmark
  positions in zone metres are computed once per zone.
- 3D labels are decluttered in screen space every frame (`lbl_declutter()` in `src/ui/lm_trigger.c`): major
  (tier 1, homes) before minor, then nearer first. A label whose box would overlap one already placed moves
  just above it (with a thin leader to its pin), else just below, else fades out (~0.17 s). None are placed
  over the minimap or compass (top right), the popup banner or the status bar. Hysteresis: a label shown last
  frame keeps its placement, counts as 0.6 x its distance and tests a box 2 px smaller, so labels at similar
  distances do not trade places while you walk.
- The landmark list's Landmarks tab is grouped by category (Landmark, Dorm, Dining, Athletics, Academic,
  Outdoors, Art, then the rest), nearest first within each, with "Dorm: <blurb>" under the name.
- Code: rules `lp_update()` in `src/ui/lm_trigger.c` (tests: `tests/test_lm_popup.c`), banner
  `src/ui/landmark_popup.c` (its own styling constants, ART.md section 8), hooks in `world.c`
  (`landmark_popup_zone/update/draw`), map tiers in `map.c` (`lm_pin_shown`, `lm_label_shown`).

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

`[ui] minimap` = `on` (heading-up, the default) | `northup` | `off` (the compass instead); see Minimap above.

Graphics and profiling keys: `[gfx] near_dist` (90 m: chunks closer than this draw their lod 1 detail), `[gfx] far_dist` (0 = zone fog_end + 20), `[gfx] adaptive` (1: shrink both under load) and `[debug] perf` (1: profiler overlay at start; L+R+SELECT toggles it anytime). See [PERF.md](PERF.md).

**Physics.** `phys.c` steps at a fixed 1/60 s. A slow frame runs several steps (at most 8), so the PSP at 30 fps behaves like the desktop at 60. Buildings are the chunk colliders: each ring is a wall below its roof height and a floor at it. A ring whose height is unknown (`top_dm = 0` and no building vertices found on its corners) is a wall of unlimited height. Horizontal motion is sub-stepped in pieces of 0.25 m or less, under the 0.6 m player radius, so nothing tunnels through a wall even at zip speed. Each frame, only colliders of loaded chunks within 48 m of the player are gathered (one copy per building). The grapple anchor search looks at the 3×3 loaded chunks around the player at 10 Hz.

**Sky.** Campus mode clears to the fog colour and draws a full-screen vertical gradient behind the scene: deep blue overhead, the zone's `sky_rgb`, then haze (`fog_rgb`) at the on-screen horizon. A ring of hazy low hills (higher to the south-west) sits just inside the far plane with no depth writes. The app rewrites single keys (`[gps] backend` from the GPS-source menu, `[ui] units` from the map menu, `[ui] minimap` from the campus menu) in place and keeps comments.

## Sim routes

`[gps] sim_gpx = auto` (the default) makes the Sim source replay `data/sim/<zone>.gpx` (`data/private/sim/<zone>.gpx` for a private zone) for the zone whose region is in view: Stanford's at start, a home zone's route after travelling there (the route starts at the zone's `home`). A file name instead pins one route. Routes come from `tools/make_sim_route.py ZONE` (or `--all`), which routes via points over the cached OSM way graph (`tools/cache/`), preferring footways and sidewalks and avoiding passages under buildings, and writes a **closed loop** with points at most 8 m apart, every one on an OSM way, so the interpolated dot never cuts through buildings and the loop never teleports. `tools/tests/test_sim_routes.py` checks every route is within 5 m of an OSM way. Stanford's loop (5.2 km, about an hour at 1.4 m/s): downtown Palo Alto along the University Ave sidewalk, Palm Drive, the Oval, the Main Quad courtyard, Hoover Tower and back; the Quad is at about `--sim-time 1700`. Zones without hand-picked via points (e.g. home zones) get an automatic loop of about 2 km from the zone `home` over streets reachable from it (private subdivision roads included).

The filter follows the walk with no lag (mean 0.3 m from the true track on the Stanford route, unit-tested), the map dot and the live-sync avatar use the extrapolated position every frame, and the dot turns grey when no sample arrived for 5 s (TP and pin drop then wait for a fresh fix).

### Real location vs viewing

Your **real location** is the GPS fix (or the Manual position): always the GPS-blue dot labelled **You** on the map, the blue dot / rim arrow and the "You ..." chip in 3D. Where you are **looking or visiting** is the 3D spot or the map view. The status bar ends in a pill that says which: **LIVE** (green: the 3D avatar or the map follows your real position), **FREE ROAM** (accent: free roam on the campus you are really on), **VISITING** (violet: a campus you travelled to or explored from the map, while you are really elsewhere) and, on the map, **VIEWING** (accent: panned or centred away from you). The decisions are in `src/core/presence.c` (unit-tested in `tests/test_presence.c`, end to end in `tests/view_e2e.sh`, `make -f Makefile.desktop viewtest`).

- **Open map** (START in 3D) centres the map on the 3D spot, marked with an accent arrow labelled **3D view** (facing where you faced; "You / 3D view" when it is on your real position). Your real position keeps its own **You** dot, or an edge arrow "You 31 mi" pointing at it when it is off screen. The hint bar says ✕ my location and ○ back to 3D.
- **Back to 3D** (○ on the map, or START > Back to 3D view) puts you on exactly the spot you left: same zone, position, height (a roof stays a roof), facing, camera and gear, and the same mode. Free roam stays free roam: leaving the map never re-syncs you. A spot left LIVE comes back LIVE only while the fix is still in that zone.
- **Return to my real location** (START in 3D and on the map, SELECT far from the fix, ✕ on the map) is the only way back to real life, and it always says so: in 3D on your own campus a short fade with "Returning to your location...", then LIVE at the fix. Visiting another campus it asks first: "You're in Stanford Campus. Travel back to your real location?" (✕ travel back, ○ stay here), then fades into that campus LIVE. With the fix outside every campus it offers to show it on the map. On the map it pans to you with the same label.
- **TP** (hold △ on the map): when the map follows you on a campus, "Hold △ for 3D at your location" enters LIVE with "Entering 3D at your location...". Anywhere else it is a teleport to the crosshair (next section). It never offers your GPS campus while you look at another one.
- Travel (START > Travel...) is visiting: you arrive in free roam at the campus home, the badge says VISITING, and the old 3D spot is dropped.

### Teleport anywhere (the map crosshair)

While the map is VIEWING (panned away from you) a crosshair marks the view centre, the exact teleport target. Pan with the stick, hold R with the stick to fine pan (1/4 speed), zoom with L/R. The readout beside it says what is under it (the nearest landmark pin within 14 px, else a map label within 24 px: a street or building name), the 3D zone holding it or "outside 3D areas", and how far it is from You. The prompt above the hint bar says what △ will do, and the hint bar reads "○ 3D  ✕ me  △ hold: teleport  R+stick fine  L/R zoom  START" (○ 3D only when you came from 3D).

- **On a 3D zone** ("Hold △ to teleport here (<zone>)", or START > **Teleport to crosshair**): free roam on exactly that point, facing north (the map is north-up), standing on the ground (`world_teleport` in `src/world3d/world.c`). Inside a building footprint you are moved to the nearest open ground beside it (the same spiral search as every spawn), and out of deep water to the nearest dry ground; a toast says "Moved 19 m out of a building to stand". The log line is `view: teleport target X,Z landed X,Y,Z in zone ID (nudged N m ...)`.
- **On another zone** than the 3D spot you came from: the labelled fade "Travelling to UC Berkeley..." (same zone: "Teleporting..."), then the exact spot. The badge then says VISITING (or FREE ROAM when it is the campus you are really on), and Return to my real location works as usual.
- **On no 3D zone** ("No 3D here - hold △ to set your position"): with GPS source Manual, the Manual position moves to the crosshair (saved to `config.ini [gps] fixed_lat / fixed_lon`) and the map follows it (LIVE). A dialog says "No 3D here - position set / Nearest 3D: Stanford Campus, 0.4 mi. Go there?" (✕ go there: travel to that campus's arrival point, ○ stay here). With USB or Sim the position is not changed; the dialog only offers the nearest campus.
- **Recent teleports**: the last 5 targets are listed in the map's START menu, newest first (a target within 15 m of an earlier one moves it to the front). Each is named after what was under the crosshair, else "Near <nearest name>", else its zone. Picking one centres the crosshair there and teleports. They are kept in `data/user/teleports.json` (`src/core/tplist.c`, unit-tested in `tests/test_tplist.c`).
- **Save crosshair as favorite** (START): a pin of yours at the crosshair, named after what is under it ("Spot N" otherwise), starred, so it is in the △ list's Favorites tab and the travel picker.

`tests/view_e2e.sh` checks the landing within 1 m of the target, the nudge out of a building, cross-zone travel (and Return afterwards) and a point outside every zone. On desktop, `--map-goto LAT,LON:FRAME` puts the crosshair on a point at that frame.

### START menu (map and campus)

One panel in sections, the same in both modes. The map adds Resume, Back to 3D view (only when you came from 3D), Return to my real location, Teleport to crosshair and Save crosshair as favorite (while VIEWING), Recent teleports and Travel... above the sections; campus adds Open map, Return to my real location and Travel..., and its title is the zone name. Each setting is saved to `config.ini` as soon as it changes (only that key is rewritten; comments stay):

| Row | Values | config.ini |
|---|---|---|
| Resume, Travel... | actions | |
| DISPLAY: Time of day | Auto / Day / Evening / Night. Auto shows the real phase at the place in view and the local clock, e.g. "Auto (evening, 7:42 pm local)" | `[gfx] time_of_day = auto`, `day`, `evening` or `night` |
| DISPLAY: Units | Imperial / Metric | `[ui] units` |
| DISPLAY: Campus minimap | Heading-up / North-up / Off | `[ui] minimap` |
| DISPLAY: Landmark popups | All / Major only / Off (see "Landmark popups") | `[ui] landmark_popups = all`, `major` or `off` |
| GPS: Source | USB / Sim / Manual (restarts the GPS) | `[gps] backend` |
| CONTROLS: Camera | Third person / First person (in campus it switches the live camera, like △) | `[game] camera` |
| AUDIO: Volume | Off, 10 % ... 100 % in steps of 10 | `[audio] volume = 0..100` |
| About / Credits... | action: the data sources. In a campus, its zone.json `credits` lines; on the map (or a zone without credits), OpenStreetMap (ODbL), USGS 3DEP and Natural Earth | |
| Quit | action | |

↑/↓ moves (section titles are skipped), ←/→ changes a value (✕ steps it forward), ✕ runs an action, ○ or START closes. The menu is `OptMenu` in `src/ui/ui.c` (`opt_header` / `opt_action` / `opt_value`), The settings rows and what they change live in `src/ui/settings.c` (`settings_add` / `settings_apply`), shared by `src/map2d/map.c` and `src/world3d/world.c`, which add their own action rows. In campus, Auto time of day is evaluated at your position.

**Time of day.** The menu talks to the daylight engine through `daylight_mode_set()` / `daylight_mode_get()` / `daylight_update()` / `daylight_state()` (`src/world3d/daylight.h`). Config keeps the value as an `int` with `CONFIG_TOD_*` names (`src/core/config.h`), in the same order as `DaylightMode`, so the core config code does not depend on the 3D engine; `main.c` applies `[gfx] time_of_day` at start with `daylight_mode_set()`. The clock comes from `plat_local_time()` (PSP: `sceRtcGetCurrentClockLocalTime`; desktop: `localtime_r`) and UTC from `plat_utc_time()`.

### Favorites

Places and landmarks can be starred with □ in the travel picker and in the landmark list. Favourites get a gold ★ after the name and their own first tab, **★ Favorites**, which both lists open on. Starring is shared between the lists. A favourite is keyed by the destination id (a university id like `stanford`, or a zone id). A university's map marker uses its university id, and a home landmark uses the id of the home zone it sits in, so starring Stanford in one list stars it in the other. Other landmarks are keyed `lm:<name>`.

- **Defaults** are computed at runtime, not stored anywhere: Stanford and every home start out starred.
- **Your changes** (stars you added, and defaults you unstarred) are saved right away to `data/user/favorites.json` (`ms0:/PSP/GAME/PSPNAV/data/user/` on the Memory Stick), keyed by id: `{ "format": 1, "favorites": { "stanford": false, "mit": true } }`. The app creates `data/user/` when needed. The folder is gitignored, so private home ids never reach tracked files. `scripts/run-emulator.sh` leaves the emulated memstick's `data/user/` alone (its `rsync --delete` excludes it), so favourites survive emulator runs.
- Code: `src/ui/favorites.c` (the store and landmark keys), and `dest_group()` / `dest_is_fav()` in `src/ui/dest.c` (picker groups). Tests: `tests/test_overlay.c` (`test_merge_and_favorites`).

## Travel

START > **Travel...** opens the destination picker. Its tabs are **★ Favorites / Homes / Universities**, plus **Other** only when it has entries (L/R switches, empty groups are skipped), and it opens on Favorites. The scrolling list (UP/DOWN with auto-repeat, LEFT/RIGHT page) shows a badge on each row (house, school colours, star), the name (★ for a favourite), the state/country and airport code, and the distance from you ("you're here" for the zone you're in). □ stars or unstars the highlighted place. Homes are zones with `"category": "home"` (from the private overlay). Universities come from `data/universities.json` plus zones with `"category": "university"`, sorted A–Z. When a school's marker lies inside a full campus zone (zone.json category `campus`, e.g. `stanford` in the paloalto region), the school links that zone instead of its lite `u_*` zone. So Stanford is a single Universities row that flies to the full campus, and the lite zone is not listed. Other is any remaining zone that is neither a home nor a university. A university without a 3D campus zone is marked "map only": the flight still goes there and lands you on the 2D map at its marker. The picker reads its entries through `dest_list()` (`src/ui/dest.c`), which is fed by the destination API in `src/travel/destinations.c`. Picking a zone plays a ~15 s flight: a low-poly plane (white, cardinal fin, cheatline and winglets) takes off from the origin airport, climbs, cruises along the great-circle arc above passing clouds with a little banking, descends and touches down, over a tilted 3D map of the world (Natural Earth land, coasts, lakes and borders, `data/world/world.bin`, PNWM v2 in FORMATS.md; routes across the date line draw a wrapped copy of the map). The camera chases the plane. The HUD shows both airport codes and cities, a progress bar, the phase and altitude, miles to go and a fake ETA. ✕ or START skips. The origin is the zone you are in (campus), the map-only place you last landed at, or the zone of the region in view (map); the same airport means no flight.

Zones open in free roam at their `home` or `default_spawn`. A destination with only a region opens the 2D
map there. A destination with neither centres the map on its marker and displays a toast. Live GPS
sync is available when the GPS fix is inside the active zone. The Sim source uses a zone's route when
one is present.

On PSP, flight-map cells near the camera are clipped on the CPU against the near and side planes.
Farther cells draw from cached vertex arrays.

## Known limitations

- PSP GE guard band:
  - Map zoom is capped at 18.5 on the PSP, so overzoomed tiles stay inside the ±2048 px range.
  - In 3D, the GE does not reliably clip triangles at the near plane. PPSSPP's software GE drew a garbage rectangle until this was handled. Chunks within 14 m of the camera are now clipped on the CPU against a plane 1 m ahead (`draw_nearclipped` in world.c). Their triangles within 40 m are also clipped against the four side planes, because a close triangle reaching far off-screen passes the ±2048 px guard band and the GE drops it (missing lawn during a low grapple swing in PPSSPP). The grapple line and the hill ring are clipped or filtered the same way. Real hardware is still unverified.
- The USB GPS start sequence has not been tested on real hardware. It matches the SDK headers and the GPSemu hooks.
- Labels are horizontal only, with no curved road names.
- A collider is a single ring with no holes. If a courtyard building's ring ever encloses its courtyard, the courtyard counts as inside the building: free roam moves you out, and the roof logic treats it as roof. The current Main Quad ring leaves the courtyard open.
- An anchor on the near edge of a roof leaves the pendulum hanging against the wall. Use ✕ (zip) or hold L (climb) to get up. Swings that release over a roof come from taller anchors: towers, trees, a taller building.
- Grapple aim has no line-of-sight test. An anchor behind a nearer building can be picked.
