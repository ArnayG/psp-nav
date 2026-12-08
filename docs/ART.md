# PSP Nav art bible

**Sunlit stylised realism.** Every place must stay recognisable from the real thing: the street layout,
the building footprints, the roof colours, the trees that actually grow there. On top of that we paint it
the way the good PSP-era open-world games did, with low-poly shapes, vertex colour and small textures. Light
is warm, shadows are cool, silhouettes are chunky and the palette is saturated but harmonious. The world
should look like a postcard of the place on a good afternoon, not like a survey.

This file is the reference for every model, texture, HUD and code change that touches the look. When a
rule here and a photo of the real place disagree, the photo wins on *what* is there and this file wins on
*how it is painted*.

Mock-ups and before/after captures live in `docs/art/` (public, no home zones).

---

## 1. Style pillars

1. **Warm light, cool shadow.** Never darken a colour by scaling it toward black. Lit faces lean gold
   (+R, +G a touch, -B). Faces turned away lean blue-violet (-R, +B). Upward faces pick up a little sky
   blue. That one rule does more for "less boring" than any texture.
2. **Golden-hour bias.** The default "day" sits around 4 pm: the sun is 35-50° high in the south-west,
   light is cream-coloured (`#FFF1D6`), and the horizon haze is peach-blue rather than grey.
3. **Saturated but harmonious.** Each zone type gets a five-colour palette (below). Props, trims, cars and
   NPC outfits pick their accent colours from it. Greens are never neon: grass is a yellow-green, trees a
   blue-green, so the two read apart.
4. **Chunky readable silhouettes.** At 480×272 a 6 px-tall prop must still say what it is. Exaggerate the
   identifying part about 10-20%: fatter tree crowns, deeper eaves, taller chimneys, bigger car wheels,
   larger heads and hands on people. Thin parts (poles, railings) get at least 2 px of screen width at
   10 m.
5. **Hand-painted, not noisy.** Textures use soft value variation (large blotches at 2-3 scales, ±6-10%
   value) and a few drawn details: mortar lines, a highlight on the top edge of each shingle row, a grime
   gradient near the ground. Avoid per-pixel random noise; it shimmers at 480×272 and reads as "procedural".
6. **Variety without chaos.** No two repeated objects are identical: each instance gets a small hue/value
   jitter (±4° hue, ±6% value), a random yaw and ±8% scale. Big colour moves stay inside the palette.
7. **Life over detail.** A bird taking off or a flag moving is worth more than another 200 triangles of
   cornice. Spend the triangle budget on motion and people (section 6).

## 2. Light and grading

The world is lit at build time (vertex colour) and lightly graded at load time on the device.

### 2.1 Build-time shading (tools/zone_common.py)

Today `shade()` returns one number, so a shadowed wall is the same hue as a lit one, only darker. The target
is an RGB light model:

```
light = AMBIENT_RGB                        # cool sky fill:   (0.56, 0.60, 0.70)
      + SUN_RGB * max(n·sun, 0) * DIFFUSE  # warm key:        (1.00, 0.93, 0.80) * 0.50
      + SKY_RGB * max(n.y, 0) * SKY        # sky bounce:      (0.55, 0.70, 0.95) * 0.08
      + BOUNCE_RGB * max(-n.y, 0) * 0.04   # ground bounce:   (0.80, 0.70, 0.50)
colour = albedo * light
```

### 2.2 Load-time grade (src/world3d/grade.c)

Until every zone is rebuilt with the RGB model, the device applies a cheap per-vertex grade when a chunk is
decoded (integer maths, once per load, never per frame):

* saturation × ~1.12 around the vertex luminance;
* split toning by luminance: dark values get a blue-violet lift, bright values a gold lift (a 256-entry
  table per zone grade);
* a gentle S-curve on value for contrast.

The grade is picked per zone (`grade_select()` from the zone id/style: California, Midwest, Florida, or the
neutral campus preset) and does not change with time of day. The daylight engine (`src/world3d/daylight.h`)
tints the result per frame through `r_world_light(daylight_state()->world_light)` and drives sky and fog, so
the two stack: grade = the region's identity, daylight = the hour. `PN_GRADE=off|campus|california|midwest|
florida` overrides the preset on desktop for before/after captures.

![grade off / on, Stanford Oval](art/grade_before_after.png)
![grade off / on: cool shaded wall, warm lit wall](art/gradeq_before_after.png)

Daylight engine follow-up (its tables live in `daylight.c`): the "day" horizon is still a cool blue-white
(`#D0E1EE`); section 3.2 wants a warmer peach-blue (`#F2E2C8`) for the golden-hour bias.

### 2.3 Vertex-colour baking rules (for every builder and model script)

| Rule | Amount | Where |
|---|---|---|
| AO at wall bases | ×0.78 at the ground, back to ×1.0 by 0.9 m, slightly blue (−4% R) | every wall that meets terrain; `WALL_FOOT_DARK` |
| AO under eaves | ×0.85 for the top 0.4 m of a wall under an overhang | houses, arcades, porches |
| AO in corners | ×0.9 on the vertices of inner corners | L-shaped footprints, porch columns |
| Sky-bounce tint | +8% blue-cyan on faces with n.y > 0.7 | roofs, ground, tops of walls |
| Per-object jitter | hue ±4°, value ±6%, seeded by object id | trees, houses, cars, props, NPCs |
| Fake rim light | +12% value, warm, on the 1-2 highest/outermost vertex rows of a silhouette (tree crowns, roof ridges) | trees, roofs |
| Night windows | window quads keep a flag so the daylight engine can light them warm (`#FFC774`) | facades |

Never bake a light colour that is pure white or pure grey. Never darken below 25% value (the PSP's 5650
colour crushes everything below that to mud).

## 3. Palettes

Hex colours are albedo (before lighting). Each zone type has: **ground**, **foliage**, **built** (walls,
roofs), **accent** (doors, awnings, bikes, outfits, UI) and **atmosphere** (sky top, horizon, fog).

### 3.1 Zone types

| Zone | Ground | Foliage | Built | Accent | Atmosphere (sky / horizon) |
|---|---|---|---|---|---|
| **California campus** (Stanford) | lawn `#8DB255`, path `#D9C29A`, plaza `#E2CFA8` | oak `#4F7A3A`, palm `#6E9A45`, eucalyptus `#7F9C83` | sandstone `#CDB48A`, clay tile `#B65A34`, arcade shadow `#6A5A70` | cardinal `#A3262A`, sage `#7A9A6B`, gold `#E3B04B` | `#5C9BE0` / `#F2DCC0` |
| **Midwest suburb** (Indiana style) | lawn `#7FA650`, drive `#BDB8AE`, mulch `#6B4A33` | maple `#5D8A3C`, oak `#4C7337`, pine `#2F5A3E` | brick `#9E5A45`, siding `#D9D2C2`, shingle `#5B5550` | front-door red `#9C2F2A`, navy `#2E4A6E`, mailbox black `#2A2A2E` | `#6AA4E4` / `#E8E2D2` |
| **Florida suburb** (NE Florida style) | St Augustine grass `#6FA445`, drive `#D8D2C4`, sand `#E6D6AE` | palm `#5E9A42`, live oak `#4E6E3A`, palmetto `#6C8F49` | stucco `#E9DCC2`, coral stucco `#E3B79A`, barrel tile `#C77A52` | teal `#2F8F8A`, coral `#E07A5F`, sun yellow `#F2C14E` | `#4FA6E8` / `#EAF0EC` |
| **Collegiate gothic / brick campus** | lawn `#86A84F`, path `#BFB5A4` | elm `#557E3B`, ivy `#3E6B35` | limestone `#C9C1AE`, red brick `#99503E`, slate `#4C5560` | per school (two colours, from universities.json), never a logo | `#6A9FD8` / `#E4E0D6` |
| **Neoclassical / Beaux-Arts** | lawn `#8AAD52`, plaza `#D6D0C2` | plane tree `#6C8E46` | limestone `#D8D0BC`, copper `#6FA394` | per school | `#679DDB` / `#EAE4D8` |
| **Mid-century / urban modern** | lawn `#86A64F`, plaza `#C9C6BF` | honey locust `#7A9A44` | concrete `#B9B4AA`, glass `#5E7E96` | per school | `#6EA2DA` / `#E2E2DE` |
| **Spanish colonial / Texas tile** | lawn `#8FAE57`, path `#D7C09A` | live oak `#526F3B` | stucco `#E3D2B2`, red tile `#B0533A` | per school | `#5A9BE2` / `#F0DCC2` |

School colours are fine as accents (flags, banners, NPC shirts). School names, logos, mascots and seals are
not used anywhere in art.

### 3.2 Time of day

These are targets for the daylight engine; the grade (2.2) stays fixed.

| Phase | Sun / light colour | Ambient | Sky top / horizon | Fog | Notes |
|---|---|---|---|---|---|
| Day | `#FFF1D6` at 45° | `#8E9AB4` | `#5C9BE0` / `#F2E2C8` | horizon colour | default; shadows blue-violet |
| Evening (golden hour) | `#FFC27A` at 10° | `#7D7FA6` | `#4E6FB8` / `#FFB27A` | `#F3B78A` | long warm light, purple shadows; windows start to glow |
| Twilight | `#E58A6A` at -3° | `#5C5F8C` | `#2C3A78` / `#C77B83` | `#7A6A8E` | street lights on, sky pink-violet |
| Night | moon `#9DB4E0` | `#2E3658` | `#0E1530` / `#28305A` | `#1E2440` | warm windows `#FFC774`, street-lamp pools `#FFD9A0`; never pure black |

## 4. Characters

### 4.1 Proportions (player and NPCs)

About 6 heads tall instead of 7.5: head 1.18× real, hands and feet 1.25×, shoulders slightly broad. The head
is a 10-sided low-poly volume (not a cube), the torso tapers to the waist, and the limbs are beams with a
visible elbow and knee break. Target 300-450 triangles for the player, 120-180 for NPCs.

### 4.2 Face

Drawn with vertex colour on the front of the head: two dark eye dots (with a 1-vertex white catch-light on
the player), short brows that can move up for emotes, a small nose ridge and a warm cheek tint. Faces read
at 3 m and simply disappear past 15 m; that is fine.

### 4.3 Outfits

Built from parts so they combine: hair (short, curly, bun, buzz, long), top (hoodie, tee, jacket, jersey
without logo), cap (none, forward, backward), backpack (none, day pack, sling), bottoms (jeans, shorts,
joggers), sneakers in an accent colour. Colours come from the zone accent list plus a neutral set
(`#2B2D33` charcoal, `#E9E4D8` cream, `#3B5B8C` denim, `#6E7B57` olive). Skin tones are a set of six
(`#F1CCAA`, `#E2B48C`, `#C68E62`, `#A26B44`, `#7A4E31`, `#56372A`).

### 4.4 Motion (src/world3d/avatar.c)

Exaggerated just enough to read at 480×272:

* walk: 2.0 cm vertical bounce per step, arms counter-swing ±35°, slight hip sway;
* sprint: torso leans 14° forward, arms pump ±60°, bounce 4 cm;
* idle (after 4 s still): breathing, then one of: look around, stretch, check phone;
* bike: pedal IK, lean into turns, rise out of the saddle on sprint;
* jump: crouch anticipation (squash 0.9 y), stretch in the air (1.06 y), land squash (0.88 y for 0.1 s);
* grapple: the throwing arm reaches toward the anchor;
* emote: `avatar_emote()` plays a short gesture (fist pump for a basketball make, wave, shrug).
* car seat (`AV_SIT`, phase 0 standing .. 1 seated): hips drop to the seat with a forward dip mid-way, feet
  slide forward to the floor, hands come up to the wheel. Getting in and out of a car (`drive.c` boarding)
  drives it: walk to the driver door, the door swings open (64°, ease-out), sit in, the door is pulled shut;
  out is the reverse. PNMD models have no door part, so the door is a fake swing drawn by `drive_draw.c`: a
  body-coloured slab (paint sampled from the body mesh beside the door) with a trim inner face and a glass
  pane, hinged at the door's front edge over a dark opening (~16 triangles, only while it moves). The seated
  avatar sinks below the seat point when its big head would show through the roof.

  ![getting in and out, desktop](art/car_boarding_desktop.png)
  ![getting in and out, PPSSPP](art/car_boarding_ppsspp.png)

Implementation: `avatar.c` fills a joint rig per pose and builds tapered beams, oriented boxes and an
8-sided head from it (about 420 triangles), then lights it warm/cool. `AvatarState` (from world.c) feeds
the walk/sprint blend, jumps and the grapple anchor; `avatar_emote()` is the hook for minigames (hoops cheer
on a make, shrug on an air ball) and vehicles (step-out squash). START > GAME > Appearance... edits the look
live and saves it to `data/user/appearance.ini`. `tools/avatar/preview_avatar.py` renders a contact sheet
without a GPU:

![avatar contact sheet](art/avatar_sheet.png)
![START > Appearance](art/appearance_picker.png)

## 5. Props and vegetation

* Trees: crowns are 2-4 clustered blobs, not one sphere. Bottom of the crown is cooler and darker (×0.75,
  blue lift), top catches the sun (+10%, gold). The trunk is warm grey-brown, never black.
* Palms: a curved trunk with a slight lean, 6-8 fronds that droop, and a vertex wobble on the frond tips.
* Wind: near-LOD trees sway in a slow, gusty wind, palms more than broadleaves.
  *As built (2026-12-07, `src/world3d/sway.c`, no pipeline or pack change).* At chunk load the near
  tree submesh (kind 4, lod 1) is split into trees: every template starts with its trunk, so a thin
  vertical triangle standing on the ground away from the current trunk starts the next tree. Each tree
  gets its foot height, its height and a palm flag (trunk past 62% of the height: palms, sabals, slash
  pines). A vertex is displaced by `D = A * h^2` along the wind (±26° per tree), with `h` the height
  above the foot / tree height, so feet stay planted and crowns move most; palm frond tips also bob.
  `A` = 1.5% of the tree height for broadleaves and 3% for palms (×0.75-1.25 per tree, at most 0.6 m),
  about 15 cm on a 10 m oak and 45 cm on a 15 m palm. The 3-6 cm first planned is under a pixel at
  480×272 past a few metres. The chunk keeps a morph copy of those vertices as pairs `(rest - D,
  rest + D)`, and a whole tree goes to its trunk's 32 m cell, so one weight per cell never tears a
  tree. The weight is `s = gust * (0.75 sin(2πt/3.3 - φ) + 0.25 sin(2πt/1.9 - 1.7φ + 1.1))`. The gust
  envelope (0.1-1.0) has 11.3 s and 4.7 s terms, and the phase `φ` follows the position along the wind
  (40 m wavelength), so gusts roll across the campus. On the PSP the GE blends the pair itself
  (`GU_VERTICES(2)` + `sceGuMorphWeight`, `r_draw_mesh_morph`). On the desktop, and in PSP cells that
  need the CPU clipper, `mesh_blend()` does the same lerp into a per-frame static scratch, so the
  motion is identical. Cost: +16 B per near tree vertex on the PSP (pairs in the chunk's vertex
  buffer, inside the cache budget) and one morph draw per cell with trees within 55 m. Farther cells
  draw their trees at rest inside the plain range, because the sway is under a pixel or two there.
  There is no per-frame allocation. PPSSPP A/B at Palm Drive: about +0.2-0.3 ms of draw CPU and +6 draws. Measured numbers are in [PERF.md](PERF.md) ("Tree wind sway"). Switches: `PN_NO_SWAY=1`
  (off, for A/B checks), `PN_SWAY_T=S` (deterministic clock for frame pairs) and `PN_SWAY_PROF=N`
  (logs the cost every N frames).

  ![wind sway frame pair, desktop](art/wind_sway_desktop.png)
  ![wind sway frame pair, PPSSPP](art/wind_sway_ppsspp.png)
* Street furniture (benches, lamps, bins, hydrants) uses the zone accent colours sparingly: one accent per
  object, the rest neutral.

## 6. Life in the world (budget)

Cheap motion makes a place feel inhabited. Budget on the PSP path: < 1.5 ms/frame CPU and ≤ 600 extra
visible triangles in total.

* Ambient NPCs: ≤ 8 visible; walk the OSM footway graph (`nav.bin`), simple avoidance; campus: students walking,
  biking, sitting on benches; suburbs: joggers and dog walkers. LOD: full figure < 25 m, 12-triangle
  impostor < 60 m, nothing beyond.
* Birds: small flocks on lawns that scatter when the player gets within 4 m.
* Squirrels on Stanford lawns, palm fronds swaying, morning sprinklers in suburbs, flags on poles, parked
  bikes in accent colours, fountains with animated water.
* Implementation: `src/world3d/ambient.c` (switch: `[gfx] ambient = on|off`). With the zone's
  `nav.bin` (`tools/zone_nav.py`, FORMATS.md), movers follow the path graph:
  * **Walkers** keep to sidewalks and footpaths and cross roads only at crossings and junctions. They
    sometimes stop for a few seconds at a bench or a POI.
  * **Joggers** use the same walk edges.
  * **Dog walkers** prefer footpaths and lawn edges.
  * **Cyclists** ride the road and cycleway network in the traffic-side lane (left in the UK and India)
    and slow into junctions.
  * **Local avoidance** of the player, other people and small props is a lateral offset from the path
    line.
  * **Stuck movers.** A mover that makes less than 0.3 m of progress in 2 s is re-routed to the nearest
    node. If it is still stuck after another 2 s, it fades out and respawns out of view.

  Zones without `nav.bin` keep the old wandering on the paved ground paint. Benches, picnic tables,
  fountains and flagpoles come from `data/zones/<id>/ambient.json` (`tools/zone_ambient.py`, OSM).
  Every university zone and both homes have the file (FORMATS.md "ambient.json"):
  * **Campuses:** where OSM maps few benches, benches are added beside the main paths (the runtime draws
    them, ~20 triangles). A pair plays frisbee or catch on parks, pitches and big lawns in the daytime.
    Walkers pause at entrances, cafes and bike racks. A campus with no mapped flagpole gets a school flag on
    a runtime pole. Flags and some outfits (tops, caps, frisbees) use the school's two colours from
    `tools/universities.yaml` (no logos). The share of students (backpacks, school colours) against staff
    and visitors grows with the campus area, from 60 % to 90 %.
  * **Homes:** sprinklers on a few front lawns in the morning (local 5:30-10:30, `PN_AMB_MORNING=1/0`
    forces them), kids' bikes on some driveways, a mail carrier on the sidewalks in the daytime, one dog
    walker that keeps to the street sidewalk, and a sun umbrella and floats at the Florida pool.
  * **Budget:** scene props (generated benches, poles, parked bikes, pool props) are drawn first, within
    150 triangles, so they never pop with the crowd. People share the rest of the 600. Sprinkler spray
    (30 blended triangles each, up to 3) comes after the fountain.
  Measured numbers are in [PERF.md](PERF.md) ("Ambient life").

## 7. Textures

Tiles are 32-64 px, 4-bit or 8-bit palettised on the PSP. Each tile:

* has 2-3 scales of soft value blotches (±6-10%), no single-pixel noise;
* is warmer in the mortar and joints than a photo would be (mortar `#CFC2A8`, not grey);
* has a weathering gradient on the bottom 15% (darker, slightly green or brown depending on region);
* windows: a vertical sky gradient (`#9CC3E6` top to `#3E5672` bottom) with one diagonal glint;
* roof tiles: per-tile colour variance of ±8% value and ±3° hue, a highlight along the top edge of each row.

Decals (alpha-tested quads, drawn after the ground): oil stains on driveways, chalk on Stanford paths,
crosswalk wear, leaf litter under trees. One decal pass per chunk, max 40 decal quads per chunk.

**As built (phase 4).** `tools/textures/make_tiles.py` follows the list above with two exceptions:

* *No bottom-15% weathering in the tiles.* Repeating materials use world-aligned planar UVs
  (`zone_common.planar_uv`: v = height / tile_m), so the bottom of a tile is at every whole multiple of
  tile_m above sea level, not at the wall base; a grime band in the tile would stripe walls every 2 m.
  The wall-base darkening is the baked vertex AO instead (2.3, `WALL_FOOT_DARK`).
* *Warm mortar is relative on the device.* The runtime `world` set neutralises every repeating tile to a
  grey mean (`make_world_set.py`) and puts the colour in the vertex colour, so a joint can only be up to
  1.25x the wall colour per channel. On buff brick and sandstone the `#CFC2A8` joints come through; on
  dark red brick they read as a light warm pink-tan.

Blotches are weighted to the smaller of the three scales on small-module tiles (brick, concrete slabs):
a 1 m blotch in a 2 m tile repeats as a visible grid on long walls.

Decals are built by `tools/zone_decals.py` as **opaque vertex-coloured ground polygons**, not alpha
quads: chunk meshes carry no alpha (5650 vertex colour on the PSP path) and the world renderer draws
textured chunks without alpha test, so this needs no engine change, no texture memory and no extra draw call (they join the
near-LOD ground submesh, 3-4 cm over the paint, under the 6 cm line decals). They are in the droppable
decal tier (`DECAL_KEYS`, shed first by `enforce_budget`) and capped per chunk (campus: oil 5, chalk 12,
leaf litter 6 patches; suburbs, which sit at their 160 MB pak limit: oil on ~6% of driveways, 2 per chunk,
no litter). Patches are 5-6-gons and are split at chunk edges. Oil drips in parking lots and on driveways, rows of pastel chalk "letters" on
the Main Quad / White Plaza walks, leaf-litter patches under mapped broadleaf trees (off roads and
buildings), and crosswalk wear as a per-vertex mix of the zebra stripes toward the road colour. Stanford
cost: +1% near triangles (2726 -> 2752 average per chunk), +0.8% pak. University (lite) zones get none.
If the renderer ever gains alpha-tested ground decals, the same polygons can carry a decal material.

## 8. HUD and UI

* Panels: rounded rectangles (3 px corner at 480×272), cream body `#FAF7F1`, 1 px darker rim, a 2 px accent
  bar on the left or top edge in the zone accent colour.
* Accent per region: California `#A3262A`, Midwest `#2E4A6E`, Florida `#2F8F8A`; universities use their
  primary school colour.
* Motion: toasts slide in from the top (150 ms ease-out) and fade out; pickers and menus open with a
  120 ms scale/slide ease and close in 80 ms. Never animate anything for longer than 200 ms.
* Text stays the 8 px bitmap font, dark on light, with a 1 px halo when drawn over the 3D view.
* Icons: 2-colour, 9-12 px, drawn on whole pixels.
* **Night HUD.** In the 3D world the HUD follows the daylight engine (`src/ui/ui.c`, sun elevation from
  `daylight_state()`) in three stages, never a half-way blend, because dark-on-light crossing light-on-dark
  is the one mix with no contrast:
  * *Day* (sun above +6°, or the 2D map and travel screens): the cream look above.
  * *Evening* (golden hour, sun at or below +6°): the cream is dimmed about 11% (`#E0D8CC` body), so there
    is less glare against the dusk sky. Text stays dark.
  * *Night* (sun at or below -2°, from the time street lights come on): a deep blue-grey body `#242A3A`
    (never black), a cool rim `#565E76`, warm off-white text `#E8E0D2`, dim text `#989CAC`, and a dark
    label halo over the 3D view. Accents are lifted to about 0.5 luminance and desaturated 22% so that
    selected rows and titles still read. The minimap disc dims and cools (map tint about `#9BA5C5`).
  * The stage boundaries have 1° of hysteresis. Between stages the HUD eases over about 2.5 s, and the
    text flips from dark to light within the middle 30% of the evening-to-night ease. Arriving in a zone
    starts in the right stage, with no fade. Colours go through `ui_hud_col()` (`COL_PANEL`, `COL_TEXT`,
    `COL_TEXT_DIM` and `COL_LABEL_HALO` in `palette.h`) and `ui_night_mix(day, night)` for one-off
    colours. `PN_HUD_NIGHT=0|0.5|1` forces a stage for captures.

  ![night HUD, desktop: day / evening / night](art/night_hud_desktop.png)
  ![night HUD, PPSSPP: day (top) and night (bottom)](art/night_hud_ppsspp.png)

## 9. Process

* Every look change gets before/after captures at the same spots: desktop (`--screenshot`) and PPSSPP
  (`scripts/ppsspp-autotest.sh` on `emu-test/` only).
* 30+ fps on the PSP path stays a hard requirement; measure with the perf overlay.
* Home zones may be used for local captures but are never committed.
