# Handoff to Codex (2026-12-12)

The rules are in `AGENTS.md` at the repo root. Read them first.
- **Old log:** the earlier agents' log and briefs are in the old checkout's `.orchestrator/` (`STATE.md`, and
  `briefs/_RESUME_HEADER.md` for gotchas). That folder is gitignored, so copy it if you want the history.
- **State:** all committed work is on GitHub `main`. Code matches old local `main` 3ab881a plus this handoff.
- **In-flight work:** saved as snapshot branches on GitHub (see below): `wip/stony-brook`,
  `wip/stanford-r22`.
- **EBOOT:** `EBOOT.PBP` matches `src/`; nothing in `src/` has changed since 582163b.
- **Catalogue:** 82 campuses (`MAX_UNIS` 96). The public catalogue lists Stanford only.

## User decision 2026-12-12: retire the LiDAR-mesh method; use LiDAR to improve the normal campuses
The user's words: "give up on lidar method it looks like trash. instead, try to use lidar to help inform the
current versions of each of the campuses".

1. **Retire `stanford_lidar`** (`buildings_source: lidarmethod`, `tools/lidarmethod/`,
   `zone_lidar_buildings.py`):
   - Remove it from the app catalogue and manifest: `data/manifest.json` line ~89 and the `tools/regions.yaml`
     `stanford_lidar:` zone.
   - Remove its tests, or keep them as a skipped fixture.
   - Stop refreshing its pack. Delete `data/zones/stanford_lidar/` once the manifest no longer lists it, and
     tell the user to delete it from the Memory Stick.
   - Keep any generic helper the normal pipeline imports (`zone_lidar_trees.surface_colour` is used by
     `build_zone.py`).
2. **Use LiDAR to improve the normal campus builds.** Today `campus_lidar.HeightSurface` (3DEP DSM − DTM)
   gives building heights and canopy-peak trees (`fetch_lidar.py --only <id>`). Extend it, generically,
   for every campus:
   - **Roof shape:** classify flat, gable or hip per footprint from DSM slopes and ridge lines. Use it where
     OSM has no `roof:shape`, or where OSM's shape contradicts the LiDAR. Also derive the eave height and
     `roof:height`. This is the same storey and roof-height problem fixed by hand in 158e2df and a4dbabc.
   - **Stepped buildings:** split a footprint into height clusters, giving building:parts-like tiers, when
     the DSM shows clear levels and OSM has no parts.
   - **Check landmark models:** compare hand-model heights and setbacks against the DSM, and report anything
     off by more than 2 m.
   - **Missing buildings:** report DSM blobs over 3 m high with no OSM footprint. Optionally add plain boxes,
     behind a per-campus flag.
   - **Trees:** crown radius and height per canopy peak (some of this exists), and remove procedural trees
     where the canopy height model says there are none.
   - Each piece needs a test and a per-campus audit report. After that: a fleet rebuild, gates, publish.

## Work in flight when Claude stopped (usage limit, 12:50 EST)
- **Stanford round 22**, GitHub branch `wip/stanford-r22`: unfinished, untested and ungated. Rebase or
  cherry-pick onto `main`. It changes:
  - `tools/build_zone.py`: fountain basins on the procedural branch, Stanford only.
  - `tools/models/cantor.py`: the Cantor rotunda drum as an overlay on the OCM model.
  - `tools/zone_landmarks.py`.
  - Next for this round, also planned: the Roble/Branner hill, the Old Union/White Plaza ground (fountains,
    the Claw), the Clock Tower and Main Library approach, the Medical Center entrance and the Dish trail.
    Finish, run full gates (sweep, colliders, tests), commit hunk-only, then republish `stanford`.
- **Stony Brook, a new campus**, GitHub branch `wip/stony-brook`: unfinished, no gates run, no hand-built
  landmarks yet. It contains:
  - `tools/universities.yaml` (the stony-brook row, `listed: false`), `data/universities.json`,
    `data/manifest.json`.
  - `tools/campuses/stony-brook.yaml`, `tools/style_profiles/campus_u_stony-brook.yaml`.
  - The built pack (`data/zones/u_stony-brook/`, not in git) is only in the old checkout and should be
    rebuilt anyway.
  - **Problem:** its first build logged "Copernicus DEM GLO-30" for elevation. 3DEP probably returned a 502
    and the build fell back. Rebuild online once 3DEP responds, so the terrain is USGS 1/3″ or better.
  - **Landmarks:** the Charles B. Wang Center (pagoda tower, pavilions), the Staller Center, Melville
    Library.
  - **Then:** add it to `private/preview_campuses.txt`, run the gates and commit.
- **Next campuses (approved):** RPI (EMPAC, the '86 Field gate and Approach steps, Russell Sage Lab), then
  Santa Clara (Mission Santa Clara de Asís and bell tower, Mission Gardens arcades, de Saisset). Then UC
  Merced.
  - Run the privacy check on every diff.
  - Before downloading a NorCal extract, look in `tools/cache` for an existing California or NorCal `.pbf`.
- **Fleet #2** (facade fit + levels-roof rise) is done: bench-pin commits 84333ca..fe206ca. Its leftover
  worktrees `build/ff2`, `build/ff2b` and `build/ff2c` (at 2e2b55b) can be removed with
  `git worktree remove --force`, after checking they hold nothing unique.
- **Fleet #3 is still to do.** Rebuild at HEAD ≥ 3ab881a:
  - every campus built before 50e8ea1 (levels_roof_rise);
  - every campus changed by ef8bfa9 (merge_model_parts): bu, michigan, rochester, ucsd, unc, nyu, usc;
  - the campuses that couldn't be scanned: columbia, cornell, harvard, princeton, uchicago, ucla, uoft,
    ut-austin;
  - uoft also for 5b4b77f (slate roof).
  - **Skip** stanford*, pitt, cmu, brandeis, yale and penn; they are already current.
  - Hot-spot disks come from the sweep, and pins are committed separately. Do this after the LiDAR work if
    that work changes building output, so the fleet is built only once.
- **Zone-cap drops** on UF (3), Georgia Tech (1) and UCI (2) (low priority): diagnose with `drops/diag.py`
  in the WorldCraft agent's scratch area. Not started in the repo.
- **Left only in the old checkout, on purpose:**
  - A no-op `tools/regions.yaml` reorder.
  - `docs/PIPELINE.md` and `tools/style_profiles/florida_ne_2000s.yaml`, which belong to the private home-zone
    work. These stay off GitHub.
  - Stray `tools/*.orig` files.
- **GTA:** the user's GTA setup is a separate project in its own Desktop folder. Never touch it (see
  AGENTS.md).

## How to update the user's PSP
After any publish, tell the user which folders to copy: `data/zones/<zone>/`, plus
`private/preview_campuses.txt` when a campus is added, plus `EBOOT.PBP` only when `src/` changed.
