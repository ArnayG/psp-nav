# Notes: WorldCraft (and Arnis) — how they turn the real world into Minecraft, and what we can borrow

Researched 2026-12-08. Sources: worldcraft.gg, nativefirst.ai/blog/worldcraft-minecraft-earth, 36kr (APPSO interview),
maketecheasier.com/worldcraft-minecraft-earth-1to1-server, arnismc.com guides, github.com/louis-e/arnis.
WorldCraft is closed and has no technical write-up, so its internals are the **creator's claims relayed by press**.
Arnis is open source (Apache-2.0), so its pipeline is verified.

## WorldCraft (worldcraft.gg, Thijs Simonian, launched 2026-11-16)
- **What it is:** a Minecraft server where `/go <address>` generates that place at 1:1 on first visit and then keeps it.
  The creator estimates that pre-generating the whole planet would take about 2 PB.
- **Data (stated on the site):** "OpenStreetMap and other open map and elevation data." The site also says
  "where the data is thin, there are fewer buildings: we don't make any up."
- **Pipeline (press, from the creator):** three layers.
  1. Elevation gives the terrain.
  2. OSM gives road position and orientation, plus building footprints.
  3. "3D aerial images" give roof shapes, colours and partial structures.
- **The "SOTA generator" is not an end-to-end neural net.** It is "program learning":
  - a rule program with small distilled classifiers embedded in it;
  - the classifiers make local judgements, such as what kind of building or roof this is;
  - the rules turn those judgements into blocks.
  - About 250 AI agents (driven via Astra, then Claude) edited the rules and scripts, rendered the output, compared it
    against reference data and graded it, keeping changes that scored better ("hillclimb"). The creator admits the
    resulting rules are "almost incomprehensible to humans."
- **Interiors:** furnished homes generated to fit the outline, plausible rather than copied. This is not demonstrated in launch material.
- **Weaknesses:**
  - Detail is only as good as the data: where it is thin you get uniform defaulted blocks.
  - Coverage gaps (for example AU/NZ at launch).
  - Launch overload.

## Arnis (open source, verified)
- **Elevation:** Mapterhorn (Copernicus GLO-30 plus national LiDAR, down to 1 m), with a fallback to AWS Terrain Tiles at about 30 m.
  It also lifts summits to OSM surveyed peak heights.
- **Ground cover:**
  - ESA WorldCover 10 m;
  - slopes over about 27° become rock;
  - latitude-based snow line;
  - biome from Köppen climate plus RESOLVE ecoregion.
- **Trees:** the Meta/WRI ~1 m canopy-height map places trees and sets their height, **globally**.
- **Water:**
  - from land cover plus OSM;
  - each lake has **one flat level**;
  - rivers are forced to flow monotonically downhill.
- **Buildings:** OSM **plus Overture Maps** fill the gaps (Overture merges OSM with ML footprints and heights).
  A building that is in neither cannot be generated.
- **Other:** deterministic (the same area always gives the same world), Blueprint/outline debug mode, optional interiors.

## What PSP Nav already does that matches
- Elevation-first terrain (USGS 3DEP), OSM roads and footprints, LiDAR heights and canopy (US), no invented buildings.
- Hand-built landmark models: our equivalent of BuildTheEarth-style hand detail, applied only where it matters.
- Reference side-by-sides (`tools/campus_sbs.py`): the human-graded version of WorldCraft's grading loop.

## Strategies to borrow, ranked by value for us
1. **Automated grade-and-hillclimb loop** (WorldCraft's core idea). Today agents judge side-by-sides by eye.
   - Make the grading numeric and automatic, so agents can hillclimb style parameters per campus:
     - score render against reference per view: masked colour-histogram distance per region (sky, roof, wall, ground, trees), edge/structure similarity on downsampled greyscale, building-mask IoU against a public-domain aerial (NAIP);
     - plus hard guards: the PSP perf budget (bench_render ≤ 24 ms GE), pack ≤ 30 MB, and no new glitch flags.
   - Parameters to search: per-campus wall-material mix, roof colours and forms, window density, tree density and lidar_canopy, ground colours, height defaults.
   - Keep a change only if the score improves and the guards pass, and log every trial.
2. **Classify each building, then apply rules**, instead of today's random style mix. A small classifier, or rules on
   OSM tags plus footprint shape, area, height, roof colour from aerial and the neighbourhood, puts every building into an
   archetype:
   - collegiate gothic stone;
   - Georgian brick;
   - Romanesque brick and tile;
   - modern glass and concrete lab;
   - Spanish/Mission;
   - house;
   - church;
   - parking structure;
   - industrial.
   Each archetype maps to a rule set: roof form, wall material, window pattern, trim, base. This is the "classifiers plus rules" design.
3. **Per-building roof colour and roof form from public-domain aerial imagery.** USGS **NAIP** (US, 0.6–1 m, public
   domain) can be sampled inside each footprint for roof colour (median, with shadow and vegetation rejected) and flat-versus-pitched cues.
   It can also check the canopy. Google 3D stays visual-reference-only per the user's rule; NAIP can go into the pipeline.
   Outside the US, Sentinel-2 at 10 m is too coarse for roofs, so use OSM `roof:colour` and archetype defaults there.
4. **Fill footprint and height gaps from Overture Maps** (buildings theme, ODbL plus CDLA, with credit). It covers buildings missing from OSM and
   adds better heights where OSM has no `height`/`building:levels`. That beats our defaulted-block fallback.
5. **Global canopy and land cover:**
   - the Meta/WRI 1 m canopy-height map (CC-BY 4.0) for tree placement and height on non-US campuses (Toronto, Imperial, PKU, Manipal…), which have no 3DEP LiDAR;
   - ESA WorldCover 10 m (CC-BY 4.0) for ground cover (grass versus paved versus bare) where OSM landuse is missing.
6. **Water rules:** one flat level per lake and monotonic rivers. Check against our zone_water and terrain.
7. **Summit lift and determinism checks:** cheap wins. A same-input-same-pack test should already hold; verify it.

## Constraints that still apply
- Google 3D/Street View: visual reference and manual grading only. No pixels or derived meshes in the repo.
- Private home zones: **no online requests keyed to home locations.** Only use bulk/offline datasets already
  downloaded for a region, or skip them. Never put home data in tracked files.
- PSP budgets: near cap per chunk, pack ≤ 30 MB, ≤ 24 ms GE at the densest view.
- Credits: OSM (ODbL), Overture (per-theme licence), Meta/WRI canopy (CC-BY 4.0), ESA WorldCover (CC-BY 4.0), NAIP (public domain).
