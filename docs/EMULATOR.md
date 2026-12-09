# Running PSP Nav in PPSSPP (macOS)

This runs the **real PSP build** (`EBOOT.PBP`) in the PPSSPP emulator, with the
same Memory Stick layout as a real PSP (`ms0:/PSP/GAME/PSPNAV/{EBOOT.PBP,data/}`).
For quick iteration on the code itself, the native desktop build is faster.
Use PPSSPP when you want to check the actual PSP binary.

Checked against PPSSPP **1.20.4** (`brew install --cask ppsspp`, installed as
`/Applications/PPSSPPSDL.app`).

## Quick start

```sh
scripts/run-emulator.sh
```

That one command:

1. builds the EBOOT (`make`, with `PSPDEV=<repo>/toolchain/pspdev`)
2. copies the EBOOT and `data/` to `emu/memstick/PSP/GAME/PSPNAV/`
3. sets the GPS backend in the **emulated** copy of `config.ini` (your `data/config.ini` is never touched)
4. starts PPSSPP muted, in a sandbox under `emu/`, with the PSP Nav key layout, and prints the controls

| Option | Effect |
|---|---|
| `--gps sim` | Replay the GPX walk (`[gps] sim_gpx`). **This is the default.** |
| `--gps fixed` | Manual or fixed position, which you can move from the START menu |
| `--gps usb` | The real `sceUsbGps` code path. In PPSSPP this reports a fixed point in London (see below). |
| `--fullscreen` | Start fullscreen. This isn't saved to PPSSPP's config. Esc then *Exit* to quit. |
| `--no-build` | Skip `make` and use the existing `EBOOT.PBP` |
| `--no-sync` | Don't recopy the EBOOT or `data/`, so changes made inside the emulator are kept (for example, pins added to `landmarks.json`) |
| `--sound` | Unmute. Audio is off by default. |
| `--keys app\|ppsspp\|keep` | Keyboard layout (see Controls). The default is `app` on the first run, then `keep`. |
| `--timeout N` | Kill PPSSPP after N seconds, for smoke tests |
| `--setup-only` | Prepare the sandbox and the emulated Memory Stick, then exit without launching (`scripts/ppsspp-autotest.sh` uses this) |

Environment overrides:
- `EBOOT=/path/EBOOT.PBP` uses a specific build. Otherwise the script looks in `./`, `build/psp/` and `build/`.
- `MAKE_ARGS="..."` passes extra arguments to `make`.
- `PPSSPP_APP=/path/PPSSPPSDL.app` uses a different PPSSPP install.
- `PSPDEV=...` uses a different toolchain.

Unless you pass `--no-sync`, each launch overwrites the emulated `data/` with the repo's `data/`.

## How the sandbox works (your normal PPSSPP setup is untouched)

On macOS, the SDL build of PPSSPP keeps both its Memory Stick and its config
(`PSP/SYSTEM/ppsspp.ini`, `controls.ini`, save data and states) in
**`$HOME/.config/ppsspp/`**. It reads `$HOME` from the environment. You can
override that folder by picking one in PPSSPP's GUI, which stores the choice in
the macOS defaults key `org.ppsspp.ppsspp UserPreferredMemoryStickDirectoryPath`.

PPSSPP has no portable mode or command-line flag for this on macOS.
(`memstick_dir.txt` is only read on Android and UWP.) So the scripts do this:

```
emu/
  home/.config/ppsspp -> ../../memstick   # symlink
  memstick/                                 # ms0:/
    PSP/GAME/PSPNAV/EBOOT.PBP, data/        # the app
    PSP/SYSTEM/ppsspp.ini, controls.ini     # PPSSPP's config for this sandbox
    PSP/SAVEDATA/, PSP/PPSSPP_STATE/        # saves and save states
  ppsspp-overrides.ini                      # forced settings (mute, no update check)
  ppsspp.log                                # log file
  isos/                                     # your own UMD dumps (run-iso.sh)
```

PPSSPP is started as `HOME=emu/home PPSSPPSDL --appendconfig=emu/ppsspp-overrides.ini --log=emu/ppsspp.log <EBOOT>`.
We checked this: after a run, `~/.config/ppsspp`, `~/Library/Application Support/PPSSPP`
and the `org.ppsspp.ppsspp` defaults domain still don't exist.

The scripts **refuse to launch** if a GUI-chosen memstick folder is set,
because PPSSPP would then use that folder instead of `emu/`. To clear it, run:
`defaults delete org.ppsspp.ppsspp UserPreferredMemoryStickDirectoryPath`.

`emu/` is gitignored. Delete it at any time to reset the sandbox.

### What ms0:/ path the app sees
Booting `emu/memstick/PSP/GAME/PSPNAV/EBOOT.PBP` gives the app:
- `argv[0] = "ms0:/PSP/GAME/PSPNAV/EBOOT.PBP"`
- the current directory `ms0:/PSP/GAME/PSPNAV/`

That's exactly like a real PSP, so resolving `data/` next to the EBOOT works.
PPSSPP finds `ms0:/` by looking for `PSP/GAME/` in the EBOOT's host path. If you
drag an EBOOT that lives somewhere else onto PPSSPP, it boots with the working
directory set to `umd0:/`, which is the EBOOT's folder.

## Controls

On the first run, `run-emulator.sh` installs a key map preset that matches the
**PSP Nav desktop build** (docs/APP.md), so you use the same keys in both
places. The preset is `scripts/ppsspp-controls-app.ini`, and it's copied to the
sandbox's `controls.ini`. After that, the script leaves `controls.ini` alone so
your GUI remaps survive. To switch, pass `--keys app` (reinstall the preset) or
`--keys ppsspp` (PPSSPP's built-in defaults). `run-iso.sh` never changes the mapping.

| PSP | PSP Nav preset (`--keys app`) | PPSSPP default (`--keys ppsspp`) |
|---|---|---|
| Analog stick up / left / down / right | **W / A / S / D** | **I / J / K / L** |
| Analog stick, push lightly (hold) | Right Shift | Right Shift |
| D-pad | **Arrow keys** | **Arrow keys** |
| ✕ Cross | **K** or **Space** | **Z** |
| ○ Circle | **L** | **X** |
| □ Square | **J** | **A** |
| △ Triangle | **I** | **S** |
| L / R triggers | **Q / E** | **Q / W** |
| START | **Enter / Return** | **Space** |
| SELECT | **Backspace** or **Tab** | **Enter / Return** |
| PPSSPP pause menu (settings, exit) | Esc | Esc |
| Fast-forward (hold) | (not bound, because Tab is SELECT) | Tab |
| Speed toggle | ` (backtick) | ` (backtick) |
| Rewind | (not bound) | Delete (Backspace) |

PSP Nav's desktop build also has T/F/G/H to move the Manual GPS position.
That's desktop-only. On the PSP and in PPSSPP, the **D-pad** moves the
position when the GPS source is Manual (`--gps fixed`).

What the buttons do in PSP Nav (full table in docs/APP.md):
- **Map:**
  - the stick pans, L/R zoom, ✕ recenters
  - □ drops a pin
  - △ opens the landmark list. Hold △ for 0.7 s inside a zone to teleport to campus.
  - START opens the menu (GPS source, units, quit)
- **Campus:**
  - the stick walks in free roam, R sprints, L + stick orbits the camera
  - SELECT toggles live-sync / free roam
  - △ switches between first and third person
  - START opens the menu

### Game controller
SDL game controllers (Xbox, PlayStation DualShock 4 / DualSense, Switch Pro and
most others macOS recognises) work without setup, in both layouts:
- bottom/right/left/top face buttons go to ✕ / ○ / □ / △. On an Xbox pad that's A/B/X/Y. On a PlayStation pad it's simply the same symbols.
- LB/RB go to L/R
- Start/Menu goes to START, and Back/Share/View goes to SELECT
- the left stick goes to the analog stick, and the d-pad to the d-pad
- the left trigger opens PPSSPP's pause menu, and the right trigger is analog fast-forward

### Remapping
Press **Esc**, then go to **Settings → Controls → Control mapping**. Click a PSP
button, then press the key or controller button to assign. The mapping is saved
to `emu/memstick/PSP/SYSTEM/controls.ini`, which belongs to the sandbox, so your
normal PPSSPP install keeps its own.

The file has a `[ControlMapping]` section with `Button = device-keycode[,...]`
entries:
- device `1` is the keyboard, and `10` is the first controller
- keycodes are Android-style, for example `29` is A, `62` is Space and `66` is Enter

To change the shipped preset, edit `scripts/ppsspp-controls-app.ini` and run
with `--keys app`.

## What is and isn't emulated

| Feature | In PPSSPP |
|---|---|
| CPU, GU rendering, controls, file I/O on ms0: | Yes |
| 64 MB extended RAM (`MEMSIZE=1`) | Yes. PPSSPP emulates a PSP-2000/3000 memory map by default. |
| Exact speed and frame time of a PSP-3000 | **No** (see Performance) |
| **USB GPS (`sceUsbGps`)** | **Stubbed, at a fixed fake position.** See below. |
| GPSemu / phone GPS over Wi-Fi | **No.** It only works on real hardware. |
| Wi-Fi | Disabled in the sandbox |

### GPS in the emulator: use `sim` or `fixed`
This comes from PPSSPP's source (`Core/HLE/sceUsbGps.cpp`, `sceUsb.cpp` and `sceUtility.cpp`, v1.20.4):

- `sceUtilityLoadUsbModule(PSP_USB_MODULE_GPS)` returns 0. It isn't implemented: PPSSPP only logs `UNIMPL sceUtilityLoadUsbModule(5)` as an error and carries on. `sceUsbStart(...)` returns 0.
- `sceUsbGpsOpen()` succeeds, and after that `sceUsbGpsGetState` reports 3 (ON).
- `sceUsbGpsGetData()` always returns the same **hard-coded fix**:
  - **lat 51.510357, lon -0.116773** (central London, by Waterloo Bridge)
  - altitude 19 m, speed 3 km/h, bearing 35°, HDOP 1.0
  - 12 satellites

  The date and time are the host's current UTC time. The position never moves.
- **There's no way to feed in a host location on macOS.** Only PPSSPP's Android and iOS frontends push real device locations into the emulated GPS (`GPS::setGpsData`). The SDL/macOS build has no such hook, and there's no ini setting for it.

So `--gps usb` is useful only to check that the USB GPS start sequence doesn't
crash or hang. The app will see a valid fix in London, outside every PSP Nav
region. For anything location-related in the emulator, use:
- **`--gps sim`** (the default) to replay `data/sim/<zone>.gpx` (Stanford: the loop from downtown Palo Alto through campus)
- **`--gps fixed`** to set the position by hand (manual GPS, from the START menu)

Real phone GPS through **GPSemu** works only on a real PSP running ARK-4. GPSemu
is a kernel plugin that replaces Sony's USB GPS driver. PPSSPP doesn't load PSP
kernel plugins for that purpose, and its HLE `sceUsbGps` never talks to the network.

## Performance notes

- PPSSPP renders at a multiple of the PSP's 480×272, and uses your Mac's GPU
  through Vulkan/MoltenVK. Frame rates and fill-rate costs **don't represent a
  real PSP-3000**. A scene that runs at 60 fps here can drop well below 30 fps on hardware.
- Use the app's own speed limits when tuning:
  - fog / far plane (about 250 m)
  - chunk budget
  - vertex counts per display list
  - 16-bit framebuffers within 2 MB of VRAM

  Confirm on the real PSP. PPSSPP is good for **correctness**: GU state, memory use, file paths and crashes.
- For a closer look, open Settings → Graphics:
  - set *Rendering resolution* to 1× PSP
  - turn on *Show FPS counter* / *Show speed*

  To check how much headroom you have, use *Settings → System → Change emulated PSP's CPU clock*, or Developer tools → frame profiler.
- Tab (fast-forward) unlocks the frame rate. Release it before you judge speed.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `PPSSPP not found` | `brew install --cask ppsspp`, or set `PPSSPP_APP=`. |
| `No Makefile` or the EBOOT isn't found | The app hasn't been built yet. Run `make` (PSP target), or pass `EBOOT=/path/EBOOT.PBP --no-build`. |
| `error: PPSSPP has a custom memstick folder set` | Run `defaults delete org.ppsspp.ppsspp UserPreferredMemoryStickDirectoryPath` (see the Sandbox section above). |
| Black screen, or it returns to PPSSPP's menu | Read `emu/ppsspp.log`. The script's stdout also shows PPSSPP's info log, including the app's `printf` output. A missing `data/manifest.json` shows up as file-not-found on `ms0:/PSP/GAME/PSPNAV/data/...`. |
| The app says it can't find `data/` | Check `emu/memstick/PSP/GAME/PSPNAV/data/`. Don't use `--no-sync` on the first run. |
| Map is empty or shows London | You're on `--gps usb`. Use `--gps sim` or `--gps fixed`. |
| Want to start fresh | `rm -rf emu/memstick emu/home`. This resets PPSSPP settings, saves and controls in the sandbox only. |
| Sound plays | It shouldn't. The sandbox forces `[Sound] Enable=False` and all volumes to 0 unless you pass `--sound`. Check `emu/ppsspp-overrides.ini`. |
| Window opens offscreen or tiny | Esc → Settings → Graphics, or pass `--fullscreen`. |
| Log shows `ISO looks bogus, expected CD001`, `Exception handler not implemented`, `CreateFullPath(): Not yet supported` or `UNIMPL sceUtilityLoadUsbModule(2/5)` | These are harmless. PPSSPP probes every file as an ISO first. The USB module load is a no-op in PPSSPP, but `sceUsbGps*` still works (see GPS above). |
| Two PPSSPP windows fight over `emu/` | There's one sandbox. Running two `run-emulator.sh` at once makes them resync the same memstick. Run one at a time. |
| App log stops after `clocks: CPU 222 MHz` (hang at boot) | PPSSPP was killed during startup earlier and left `memstick/PSP/SYSTEM/FailedGraphicsBackends.txt`, so it fell back from Vulkan to OpenGL, where the software renderer never returns from the app's first GE list (`sceGuStart`). The scripts delete that file before every launch. Don't kill a PPSSPP that is still booting. |
| Vulkan/MoltenVK errors | Stay on Vulkan if you can. PPSSPP 1.20.4's OpenGL backend on macOS doesn't run GU homebrew here at all (see the next row). |
| OpenGL backend: black window, app frozen at boot | Not an app bug. On this Mac (PPSSPP 1.20.4 SDL), OpenGL with the software renderer never boots even the stock pspsdk `samples/gu/cube`, and with the hardware renderer the cube stops after its first `sceGuSync`. In PSP Nav the same stall shows up as the first `sceGuStart` in `init_gu` never returning. The GU setup follows the pspsdk samples (8888 framebuffer, 64-byte aligned list, `sceGuInit` → `sceGuStart(GU_DIRECT)`), and Vulkan and real PSP hardware are fine. The scripts pin Vulkan (`GraphicsBackend = 3` in `ppsspp-overrides.ini`, because PPSSPP saves an OpenGL choice into the sandbox's `ppsspp.ini`) and delete `memstick/PSP/SYSTEM/FailedGraphicsBackends.txt` before every launch. |

## Dumping your own UMDs on a PSP-3000 with ARK-4

You can also run retail games you own, in the same muted, isolated sandbox.
**Only dump discs you own, and never download games.**

### 1. Make the ISO on the PSP (ARK-4 VSH menu plus USB)
ARK-4 can expose the UMD drive over USB as a single raw ISO image. This is the
`PSP_USBDEVICE_UMD9660` USB device in ARK-4's VSH control.

1. Put the UMD in the PSP and boot to the XMB with ARK-4 active.
2. Press **SELECT** in the XMB to open the ARK-4 **VSH menu**.
3. Set **USB DEVICE** to **UMD**, and leave **USB READONLY** on. Exit the VSH menu.
4. Connect the PSP to the Mac with a USB data cable. Then on the PSP, go to **Settings → USB Connection**.
5. A drive appears in Finder containing one file, the disc image (`*.ISO`, up to 1.8 GB). Copy it to the Mac.
6. Leave USB mode on the PSP. In the VSH menu, set **USB DEVICE** back to **Memory Stick** so that USB mode shows your Memory Stick again.

Optional: to save space, you can compress the ISO to CSO with a tool like
`maxcso`. PPSSPP plays `.iso`, `.cso` and `.chd`.

### 2. Put it in `emu/isos/`
```sh
mv ~/Downloads/MYGAME.ISO emu/isos/
```
`emu/isos/` is gitignored, and its `README.txt` explains what the folder is for.
`scripts/run-iso.sh` recreates the folder if it's missing.

### 3. Run it
```sh
scripts/run-iso.sh                       # lists emu/isos/ and asks which game to start
scripts/run-iso.sh emu/isos/MYGAME.ISO   # starts this game directly
```
`run-iso.sh` takes the same flags as `run-emulator.sh`: `--fullscreen`, `--sound`
and `--timeout N`. Games are muted unless you pass `--sound`. Saves go to
`emu/memstick/PSP/SAVEDATA/`, and nothing is written outside `emu/`.
