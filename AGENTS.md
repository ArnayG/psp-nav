# PSP Nav: rules for coding agents (Codex)

Read this before any work. Then read `docs/HANDOFF_CODEX.md` (current state and task queue). Keep a running
log in `.orchestrator/STATE.md` (gitignored; create it if missing) and append one line per milestone.

PSP Nav is homebrew for a PSP-3000 running ARK-4. It has an offline OSM 2D map, GPS (GPSemu, sceUsbGps), and
3D university campuses you can walk. C + pspsdk/sceGu in `src/`. Python data pipeline in `tools/`. Baked packs
in `data/`. The user copies `data/` (plus `EBOOT.PBP` when `src/` changes) to `ms0:/PSP/GAME/PSPNAV/`.

## Hard rules (never break these)
- **Location:** keep the checkout in a Desktop folder whose name ends in `.nosync`, so iCloud never syncs it.
  Use no symlinks except `tools/cache` and `tools/.venv` into clean worktrees under `build/`. All files,
  toolchains and downloads go in Desktop folders, never `~/`. Never scan the home directory.
- **GTA is off-limits.** The user's GTA setup (`~/Desktop/gta-psp.nosync`, `~/Desktop/gta-save-backups.nosync`)
  is a separate project with precious saves. Never read, run, modify or back up anything there. Also leave the
  old `ULUS10160*` GTA save folders under `emu/memstick/PSP/SAVEDATA/` alone. PSP Nav never needs any of it.
- **Never use Overpass**, not even "just once". Never set `PN_LIVE_OVERPASS`. OSM comes from Geofabrik
  extracts and `tools/cache` only. USGS 3DEP downloads (terrain and LiDAR) are allowed.
- **`tools/cache` (~28 GB) is shared.** Never delete it.
- **Privacy:**
  - The home address, coordinates and home city or zone names never go in tracked files, commits, tests or
    public output.
  - Home data lives only in `private/` and `data/private/`.
  - `scripts/publish-public.sh` runs a privacy check. Run it after every commit and never bypass it.
- **Git:** GitHub (`ArnayG/psp-nav`, a PUBLIC repo) holds snapshot history only. Older private commits
  contain personal data and must never be pushed.
  - **Work on branches of `ArnayG/psp-nav` from a fresh clone.** Use one branch per task, pushed to GitHub.
    Merge a branch back into `main` (a PR, then merge) only once it has passed tests, `make`, the gates below
    for every campus it rebuilds, and a visual check. The result must be clearly better than `main`. Keep
    `main` always working.
  - **Old checkout `~/Desktop/psp-nav.nosync`:** read-only for coding agents, used only as a source to copy or
    symlink caches, packs and `private/` from. Never commit, push, build or run `scripts/publish-public.sh`
    there, because its old private history must never reach GitHub.
  - **Before every push:** copy `private/forbidden.txt` from the old checkout and run
    `scripts/privacy-check.sh`.
  - No `--no-verify`. Never force-push.
  - Always use `git --no-pager` (a pager once hung an agent for hours).
- **Never flip a campus's `listed` field.** The public catalogue is Stanford only. Other campuses reach the
  user's personal build through `private/preview_campuses.txt`.
- **PPSSPP:**
  - Never quit or kill the user's PPSSPP. Never use `pkill` or `killall`; stop your own processes by PID.
  - Use private, muted sandboxes (`emu-*`, `--mute-audio`) with no focus stealing (`--hidden`,
    `PN_BACKGROUND=1`, `SDL_MAC_BACKGROUND_APP=1`). Headless Chrome also gets `--mute-audio`.
- **Licences:**
  - The Stanford Open Campus Map dataset (HF `Alexanderyue/stanford-open-campus-map`) is ODbL and its credit
    must stay.
  - stanfordsimulator.com, campusmapper and Google 3D are visual reference only. Never scrape or copy them.
- **Commit nothing under `data/`** except tracked metadata (`zone.json`, `ambient.json`, `NOTICE`) when a
  rebuild changes it. `report.json`, `build_fingerprint.json` and `skyline.bin` stay untracked.
- **Concurrency:** at most 3 zone builds at once (each uses many GB of RAM).

## Fresh clone setup (what git does not carry)
Several things are gitignored or too large for git. The old working checkout,
`~/Desktop/psp-nav.nosync`, still has them, so copy them or symlink to them:
- `tools/cache/` (~28 GB): OSM extracts, 3DEP DEM and LiDAR, textures. Symlink it.
- `tools/.venv/`: recreate with `python3 -m venv tools/.venv && tools/.venv/bin/pip install -r tools/requirements.txt`
  if a requirements file exists. Otherwise copy the old venv.
- `toolchain/` (pspdev, used for `make`) and `emu*/` (PPSSPP sandboxes).
- `data/zones/*/chunks.pak` and the other built packs (~2 GB). Rebuilding all of them takes hours, so copy
  them.
- `private/`: the preview list, `forbidden.txt` (privacy-check patterns) and home data. It never goes to git.
  Copy it locally.
- `.orchestrator/`: the old agent log, briefs and reference images. Copy it for history if wanted.

## Build and test
- PSP: `make`, which produces `EBOOT.PBP`.
- Desktop: `make -f Makefile.desktop test`.
- Python: `tools/.venv/bin/python -m pytest tools/`.
- Zone build: `tools/.venv/bin/python tools/build_zone.py --zone <zone>`, which writes into that checkout's
  `data/zones/<zone>/`.
  - Never build into the live `data/`. Build in a clean detached worktree
    (`git worktree add --detach build/<name> HEAD`, then symlink `tools/cache` and `tools/.venv` into it).
  - Gate there, then publish into the main tree atomically with `campus_sbs.publish` (worktree pack into live
    `data/`). `tools/zone_publish.py --zone <z>` builds and publishes in one serialized step instead (lock,
    validate, atomic swap).
  - Remove the worktree afterwards.
- `build_zone --help` still mentions Overpass. Ignore that: with `PN_LIVE_OVERPASS` unset it reads only the
  cache and Geofabrik extracts.
- A new campus:
  1. Run `tools/fetch_lidar.py --only <id>` first, or heights fall back to style defaults.
  2. Run the first build online so USGS 3DEP terrain downloads; offline it raises (flat-terrain guard).

## Gates before publishing a zone
- **Full-zone sweep:** `tools/bench_campus.py <id> --sweep --data <scratch>/zones` must be ≤ 24 ms GE at
  every spot. The exceptions are the two Stanford Main Quad hero spots (-64,64 and 64,64), allowed ≤ 26.
- **Hot-spot fix:** add a `near_cap_areas` disk of 100 m at the spot, with cap = current × (23.8/ms)^1.5
  rounded down to 50.
- **Bench pins:** they live in `tools/bench_spots/<id>.json`. Commit them separately ("bench pins").
- **Size:** campus `chunks.pak` ≤ 30 MB; Stanford ≤ 165 MB.
- **Also required:** tests, collider coverage at 0 unexplained gaps, and the far-landmark audit.
- **Fidelity:** only model or geometry changes count. Camera-only "fixes" don't.

## Commit recipe (several agents share one tree)
Commit only your own hunks through a temp index:
`GIT_INDEX_FILE=$(mktemp) git read-tree HEAD`, then `git add` (or `git apply --cached`) only your
files/hunks, then `git --no-pager diff --cached --stat`, commit, and finally `git --no-pager show --stat`.
End commit messages with the project's usual attribution line, if any.

## Gotchas
- `prims.box` has no bottom face, so any slab seen from below needs a soffit quad. It takes radians, not
  degrees.
- The engine has a hard limit of 64 materials. App catalogue limit: `MAX_UNIS` 96 (82 used).
- The offline renderer is for renders only, not the game. Check in-game with PPSSPP sandboxes.
