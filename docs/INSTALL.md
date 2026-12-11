# Install PSP Nav on a real PSP-3000

This guide takes a stock PSP-3000 to PSP Nav running with live phone GPS. It covers the custom firmware, the
GPSemu plugin and the phone hotspot, copying the game, the controls, troubleshooting, and a short test checklist.
The emulator setup is in [EMULATOR.md](EMULATOR.md), and the detailed controls are in [APP.md](APP.md).

## 1. What you need

- **A PSP-3000** on official firmware **6.61**. ARK-4 asks for the latest 6.61 before you install it. Check
  **Settings → System Settings → System Information** on the XMB.
- **ARK-4 custom firmware**: [github.com/PSP-Archive/ARK-4](https://github.com/PSP-Archive/ARK-4). Its README
  says it works on every PSP model.
- **Persistence**, so the CFW survives a power-off. Without it, ARK-4 is a *live* CFW and you have to run
  ARK Loader again after every reboot. You have two options:
  - **Infinity 2** ([github.com/DaveeFTW/Infinity](https://github.com/DaveeFTW/Infinity)) runs a persistent
    CFW on firmware 6.60 and 6.61, with one installer for the PSP-1000, 2000, 3000 and Street and another for
    the PSPgo. Install the CFW first, then run Infinity and select it there. Make sure the Infinity release you
    use lists ARK-4 support; its README names PRO and ME.
  - **ARK-4's own cIPL** (the `ARK_cIPL` app) also makes ARK-4 permanent, and its README says it works on all
    models. Use one of the two, not both.
- **A Memory Stick Pro Duo**, or a microSD card in a Pro Duo adapter, formatted FAT32 by the PSP (**Settings →
  System Settings → Format Memory Stick**). For the free space you need, run
  `python3 scripts/psp_package.py EBOOT.PBP --size` (or `make package-size`). On 2026-12-08 the release
  package (Stanford plus your homes) was about 491 MB (468 MiB), and every campus about 1.7 GB. Leave a few hundred MB spare for saves and
  the log.
- **For live GPS**: an **Android** phone with the GPSemu companion app. GPSemu's phone app is Android only (iOS
  is listed as "soon"). With an iPhone, use a Sony **GPS-290** receiver in the USB port instead. PSP Nav uses
  the same `sceUsbGps` API for both. Without either, the app still runs with the **Manual** or **Sim** GPS
  source.

## 2. Install ARK-4 (and make it persist)

Follow the ARK-4 README for your release. In short:

1. Copy the `ARK_01234` folder to `ms0:/PSP/SAVEDATA/` and the `ARK_Loader` folder to `ms0:/PSP/GAME/`.
2. Run **ARK Loader** from the XMB Game menu. It installs the ARK modules and boots the CFW.
3. To make it persist, run Infinity 2 or ARK-4's `ARK_cIPL` (see above). Reboot and check that ARK is still
   active, for example in the ARK menu or the recovery menu.

## 3. GPSemu (phone GPS over Wi-Fi)

GPSemu ([github.com/RegularRabbit05/GPSemu](https://github.com/RegularRabbit05/GPSemu)) stands in for Sony's USB
GPS driver. It reads the position from the phone over the phone's Wi-Fi hotspot, using TCP port **52380** on
the hotspot's gateway, which is the phone itself. It stays idle in titles that don't load the GPS driver, so you
can leave it enabled.

1. **Plugin.** Download `GPSemu.prx` from the GPSemu releases page and copy it to `ms0:/SEPLUGINS/`.
2. **PLUGINS.TXT.** ARK-4 reads `ms0:/SEPLUGINS/PLUGINS.TXT` (or `ms0:/PSP/SAVEDATA/ARK_01234/PLUGINS.TXT`).
   Each line is `runlevel, path, switch`. Add this line:

   ```
   game, ms0:/SEPLUGINS/GPSemu.prx, on
   ```

   `game` loads it in every game and homebrew title. To limit it to PSP Nav, put its title ID in place of
   `game`: `PSPNV0001, ms0:/SEPLUGINS/GPSemu.prx, on`.
3. **Phone.** Install GPSemu-Android ([github.com/RegularRabbit05/GPSemu-Android](https://github.com/RegularRabbit05/GPSemu-Android)),
   give it location access, and start it. It can keep running in the background. Turn on the phone's hotspot
   with these settings:
   - **2.4 GHz band**. The PSP has no 5 GHz radio.
   - **WPA2-PSK (AES)** security. The PSP supports WPA-PSK (AES/TKIP); WPA3 and WPA2/WPA3 mixed modes don't
     work. If the phone only offers WPA3, use its "WPA2" or compatibility option.
   - A short, plain network name and password.
4. **PSP connection.** Turn on the WLAN switch. On the XMB, open **Settings → Network Settings → Infrastructure
   Mode → New Connection → Scan**, pick the hotspot, enter the key, choose **Easy** address settings and save.
   Set the saved **connection name** to match the hotspot name exactly, including case. Run **Test
   Connection**: it should get an IP address, and the **Default Router** should be the phone.
5. **Tell GPSemu which connection to use.** GPSemu writes a list of the PSP's saved connections to
   `ms0:/SEPLUGINS/GPSEMU/wifi.txt`. Delete every line except the hotspot's connection name, and save it as
   plain text with LF line endings. You can also use the GPSemu-Configurator tool linked from the GPSemu README.
6. **PSP Nav.** Set `backend = usb` in the `[gps]` section of `ms0:/PSP/GAME/PSPNAV/data/config.ini`. This is
   the shipped default. You can also switch it in the app with **START → GPS: Source → USB**. Once fixes arrive,
   the status bar shows the fix and satellite count.

You can test without a phone by having a Mac act as the hotspot and running `tools/gpsemu_mock.py`. See
[GPSEMU_TESTING.md](GPSEMU_TESTING.md).

## 4. Build and copy the game

From the repo root on the Mac:

```sh
make                                              # builds EBOOT.PBP (pspdev toolchain)
make install-psp PSP_ROOT=/Volumes/<stick>        # or:
python3 scripts/psp_package.py EBOOT.PBP --stick /Volumes/<stick>
```

This creates `ms0:/PSP/GAME/PSPNAV/` with `EBOOT.PBP`, the `data/` folder and `SHA256SUMS.txt`, then reads
every file back to check its checksum. Packaging options:

| Option | What it does |
|---|---|
| `--campuses listed` (default) | Copies only the campuses listed in `data/universities.json` (Stanford for now), plus your home zones, the map regions and the world map. Hidden campuses are skipped, which saves about 1.2 GB. The packaged `manifest.json` lists only what was copied. |
| `--campuses all` | Copies every campus pack, including the hidden ones. |
| `--preview FILE` | Personal packages only. The campuses in `private/preview_campuses.txt` (the default file: gitignored, one `universities.json` id per line) are copied and shown as if listed: the installed `config.ini` gets `[campuses] preview = ...`. `scripts/play-stable.sh` does the same in PPSSPP. `--public` never reads it and refuses an explicit `--preview`. |
| `--public` | Leaves out `data/private/`, the private home overlay. Use it for any package you give to someone else. |
| `--size` | Prints the package size of every option without copying anything. |
| `--prune` | Deletes files an earlier package left in `PSPNAV/` (for example hidden campuses from an `--campuses all` copy). Your favourites (`data/user/`) and `log.txt` are kept. |
| `--verify-only` | Checks the checksums of a stick that is already packaged. |

**Private data.** Your home zones (`data/private/`) go only onto your own Memory Stick. Never upload, share or
publish a package folder made without `--public`.

**Copying.** USB mode on the PSP is slow for several hundred MB. A card reader for the Memory Stick (or the
microSD card) is much faster. Eject the stick in Finder before you unplug it or leave USB mode. When you
update, you can overwrite the folder; the app keeps your favorites in `data/user/`.

Launch **PSP Nav** from **Game → Memory Stick** on the XMB.

## 5. Controls

| Where | Controls |
|---|---|
| 2D map | Stick: pan. L / R: zoom out / in. ✕ (or SELECT): my location, pan back to your real position and follow it. ○: back to 3D, exactly where you left it. △ tap: landmark list. △ hold 0.7 s: 3D at your location (while the map follows you) or explore the campus you are looking at. □: drop a pin. START: menu (Back to 3D view, Return to my real location, Travel...). D-pad moves the position when GPS source = Manual. The status bar pill says LIVE (following you) or VIEWING. |
| Landmark list, Travel picker | L / R: tabs. ↑ / ↓: move. ← / →: page. ✕: go-to target (list) or fly (picker). □: favorite. ○: close. |
| 3D, all gear | D-pad ← / →: orbit the camera, ↑ / ↓: tilt. L + stick: orbit. △: third / first person. □: next gear (Walk → Bike → Grapple). SELECT: live GPS sync / free roam (goes back to Walk; far from your real position it fades with "Returning to your location..."). START: menu (Open map, Return to my real location, Travel..., About / Credits...). The status bar pill says LIVE, FREE ROAM or VISITING, and a blue "You ..." chip under the minimap shows where you really are. |
| Walk | Stick: walk. R held: sprint. ✕: jump. |
| Bike | Stick ↑: pedal, ↓: brake and reverse, ← / →: steer. R held: sprint. ✕: hop. |
| Grapple | Aim at the reticle, hold R: fire and swing. Stick: pump and steer. L held: reel in and climb onto the roof. Release R: let go. ✕: jump; while hanging on the line, zip to the anchor. |
| Car | Walk up to a parked car, △: get in or out. ✕ / R / stick ↑: throttle. □ / L / stick ↓: brake, held at a stop: reverse. Stick or d-pad ← / →: steer. ○: handbrake (drift). |
| Swimming | Stick: swim. R held: sprint. ✕: climb out at a low bank or ladder, otherwise dive. |
| Hoops | △ on a court: start. Stick ← / →: aim. Hold and release ✕: shoot. □: mode. ○: leave. |
| Flight | ✕ or START: skip to the arrival. |
| Anywhere | HOME: exit. |

**START menu settings**, saved to `config.ini` as soon as they change: Time of day (Auto / Day / Evening /
Night), Units, Campus minimap, Landmark popups, GPS source (USB / Sim / Manual), Camera, and Volume. The OSM
attribution is always on the 2D map. In 3D, **START → About / Credits...** lists the campus's data sources
and licenses.

## 6. Troubleshooting

| Symptom | What to check |
|---|---|
| The game isn't on the XMB, or it crashes at boot | The folder must be exactly `ms0:/PSP/GAME/PSPNAV/EBOOT.PBP`, with no extra folder level. ARK-4 must be active: after a reboot without persistence, run ARK Loader again. |
| A red error banner at boot | Data is missing or incomplete. The banner names the full path it tried. Repackage with `psp_package.py` and run `--verify-only` against the stick. |
| `No GPS: START > GPS source` | The USB GPS driver didn't start. Check that `PLUGINS.TXT` has the GPSemu line with `on` and the right path, then quit and relaunch PSP Nav. For an indoor demo, switch **START → GPS: Source** to **Manual** (the d-pad moves you) or **Sim** (a recorded walk). |
| GPSemu doesn't connect: no fix, or the position never moves | The hotspot must be 2.4 GHz and WPA2-PSK (AES). The PSP's **Test Connection** must succeed and show the phone as **Default Router**. `wifi.txt` must hold only the exact connection name. The companion app must be running with location access. If you restarted the phone app, quit and reopen PSP Nav so GPSemu reconnects. |
| The position is off by 5 to 10 m or jumps | This is normal for phone GPS. Stand still for a few seconds outdoors. The dot turns grey when no fix has arrived for 5 s. |
| Slow loading, or a stutter when entering a campus | Entering a zone reads from the Memory Stick. Use a fast, genuine card (cheap microSD adapters are slower). Large campuses take a few seconds. |
| Copy errors or files missing after the copy | Format the stick in the PSP as FAT32, and keep enough free space (`--size`). Eject before unplugging, then run `--verify-only`. |
| ARK-4 is gone after a reboot | Persistence isn't installed. Run Infinity 2 or `ARK_cIPL` (section 2). |
| You need a log for a bug report | The app writes `ms0:/PSP/GAME/PSPNAV/log.txt`. Copy it off after the problem happens. Don't share it publicly if you were in a home zone. |

## 7. Real-hardware test checklist

Go through this once on the PSP. For every failure, write down the screen you were on, what you pressed, and
what happened (a photo of the screen helps), and copy `log.txt` off the stick.

- [ ] PSP Nav appears in **Game → Memory Stick** with its icon, and boots to the 2D map without a red banner.
- [ ] 2D map: the stick pans and L / R zoom smoothly, and labels and landmark pins draw.
- [ ] △ tap opens the landmark list. Tabs switch with L / R, and ✕ sets a go-to target with an arrow badge.
- [ ] START → Travel... lists Stanford, your home zones and the listed universities only.
- [ ] GPS: with GPSemu and the phone hotspot, the status bar shows a fix, and the dot follows you as you walk.
- [ ] TP: inside Stanford (live GPS, or Manual GPS moved onto campus), hold △ to enter 3D at your position.
- [ ] Walk in live sync, then SELECT for free roam, then SELECT again to re-sync to your GPS position.
- [ ] Free roam away, START > Open map (centred on the "3D view" arrow, your "You" dot also shown), then ○: you are back on the same spot in FREE ROAM, not re-synced. START > Return to my real location fades back to you, LIVE.
- [ ] Bike (□): pedal, steer, sprint and hop. No falling through the ground.
- [ ] Grapple (□ twice): R swings from a roof edge or tree, L climbs onto a roof, ✕ zips.
- [ ] Car: walk to a parked car, △ gets in, drive, handbrake drift, △ gets out below 10 km/h. Hitting a walker
      flattens them.
- [ ] Swimming: walk into a pool or pond, swim, dive with ✕, and climb out.
- [ ] Flight: START → Travel... → a home zone. Check the takeoff, the cruise, the landing and the home arrival,
      then fly back to Stanford.
- [ ] Night: START → Time of day → Night. Check the lights and that the frame rate holds.
- [ ] START → About / Credits... in 3D shows the OSM / ODbL and other data credits. The map shows the OSM
      attribution.
- [ ] Settings survive a restart (change Units, quit, relaunch).
- [ ] Frame rate: the 2D map feels smooth, and 3D campus walking, biking and driving stay playable. Note any
      spot where it drops badly.
- [ ] HOME → exit returns to the XMB cleanly. Sleep and wake on the map once and check that the app recovers.
- [ ] After 20 minutes or more, note the battery drain and whether the PSP gets unusually warm.
