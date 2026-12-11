# PSP Nav

PSP Nav is a homebrew navigation and exploration app for a PSP running custom firmware (built and tested for a
PSP-3000 with ARK-4).

- **2D map:** an offline OpenStreetMap vector map with live GPS, landmark pins, a landmark list grouped by
  category, and go-to arrows.
- **3D "TP in":** in a 3D zone, hold △ to teleport into a walkable low-poly world built from OSM and USGS
  LiDAR. You spawn where you really are, the avatar follows your real GPS position, and SELECT toggles free roam.
  A status bar pill always says LIVE, FREE ROAM or VISITING; the map marks your real position ("You") apart from the
  3D spot you left, ○ goes back to that spot, and START > Return to my real location is the one way back to real life.
  Pan the map's crosshair anywhere and hold △ to teleport to exactly that spot (nudged out of buildings); off every
  3D area it sets your Manual position there. The last 5 teleports are in the START menu.
  Gear: walk, a bike, and a grapple line.
- **Travel:** fly between destinations with a great-circle plane flight. The 51 university campuses from the
  [campus simulator world map](https://stanfordsimulator.com/world/) are map markers and flight destinations.
- **Private places:** an optional, gitignored overlay (`private/`, `data/private/`) adds personal places,
  such as your own home zones, without them ever entering the repo. See `docs/FORMATS.md` and
  `docs/NEIGHBORHOODS.md`.

GPS comes from the standard `sceUsbGps` API, so it works with
[GPSemu](https://github.com/RegularRabbit05/GPSemu) (phone GPS over a Wi-Fi hotspot) or a Sony GPS-290
receiver. `docs/GPSEMU_TESTING.md` covers real-hardware setup.

## Build

- **Install on a real PSP-3000:** [docs/INSTALL.md](docs/INSTALL.md) covers ARK-4, GPSemu with a phone hotspot,
  packaging, the controls, troubleshooting and a hardware test checklist.
- **PSP:** the [pspdev](https://github.com/pspdev/pspdev) toolchain, then `make`. This produces `EBOOT.PBP`;
  copy it with `data/` to `ms0:/PSP/GAME/PSPNAV/`.
- **Desktop (macOS/Linux, SDL2 + OpenGL):** `make -f Makefile.desktop` and `make -f Makefile.desktop test`.
- **Emulator:** `scripts/run-emulator.sh` runs the real EBOOT in PPSSPP. See `docs/EMULATOR.md`.
- **Data:** the large generated packs aren't in the repo. Build them with the Python pipeline in `tools/`; see
  `docs/PIPELINE.md`, `docs/UNIVERSITIES.md` and `docs/NEIGHBORHOODS.md`.

## Docs
`docs/INSTALL.md` (install on a PSP-3000), `docs/PLAN.md` (design), `docs/APP.md` (controls and app), `docs/FORMATS.md` (binary formats), `docs/PIPELINE.md`,
`docs/PERF.md`, `docs/CORRUPT_DATA.md`.

## Credits and notes
- Map data © OpenStreetMap contributors (ODbL). Elevation: USGS 3DEP (public domain). World basemap: Natural Earth
  (public domain).
- Inspired by Matthew Yu's [Stanford Simulator](https://stanfordsimulator.com). PSP Nav contains none of its code
  or assets; everything here is built from open data. The list of university names and locations is taken from
  its public world map.
- Campus building data imported from the campus simulators linked on its world map (heights, roofs, colours;
  no code): [Berkeley Simulator](https://berkeley-simulator.pages.dev) by rikh1l,
  [Princeton Simulator](https://princetonsimulator.com) by Lester Yu and
  [Imperial Simulator](https://imperial-simulator.pages.dev) by Kailun Li. Surveyed Cambridge building heights:
  [City of Cambridge GIS](https://github.com/cambridgegis/cambridgegis_data) (PDDL). Building and roof heights
  from USGS 3DEP LiDAR point clouds (public domain); London LiDAR © Environment Agency copyright and/or database
  right (Open Government Licence). Some campuses fill buildings missing from OpenStreetMap, and heights it lacks,
  from [Overture Maps Foundation](https://overturemaps.org) buildings (ODbL / CDLA-Permissive-2.0), and take roof
  colours from USDA NAIP aerial imagery via USGS The National Map (public domain). Each campus shows its sources on
  arrival and under START > About / Credits.
- Stanford buildings: Contains data from the Stanford Open Campus Map and © OpenStreetMap contributors, ODbL 1.0.
  The Stanford zone draws its buildings from the [Stanford Open Campus Map](https://huggingface.co/datasets/Alexanderyue/stanford-open-campus-map)
  1.0 (building models; database [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/), contents
  [DbCL 1.0](https://opendatacommons.org/licenses/dbcl/1-0/)), decimated and baked for the PSP by
  `tools/stanford_ocm.py`. The derived Stanford pack is shared under ODbL 1.0 (`data/zones/stanford/NOTICE-ODbL.txt`).
  Its building heights come from U.S. Geological Survey, 3D Elevation Program LiDAR. The dataset is unofficial and
  not affiliated with Stanford University.
- PSP Nav isn't affiliated with Stanford, any university, or Sony.
