# Test PSP Nav GPS on a real PSP

Run the mock on your Mac with GPSemu enabled for PSP Nav. GPSemu connects to the PSP's Wi-Fi gateway on TCP port 52380, so the Mac must be that gateway. [GPSemu plugin documentation](https://github.com/RegularRabbit05/GPSemu)

## Set up the PSP and Mac

1. Connect the Mac to an upstream network over Ethernet. Open **System Settings → General → Sharing → Internet Sharing** and open its configuration. Set **Share your connection from** to Ethernet and enable **Wi-Fi** under **To devices using**. In **Wi-Fi Options**, set a simple network name such as `PSPGPS` and a 2.4 GHz channel such as 1, 6, or 11. Choose a security option compatible with the PSP, then confirm and turn on Internet Sharing. The PSP supports WPA-PSK (AES/TKIP), whereas macOS versions that offer only WPA2/WPA3 cannot host a compatible PSP hotspot directly. If your Mac offers **None**, you can use an open test hotspot and turn it off when finished. See the fallback below if the available security options prevent the PSP from joining. [Apple Internet Sharing guide](https://support.apple.com/en-us/guide/mac-help/mchlp1540/mac) · [PSP wireless security settings](https://manuals.playstation.net/document/en/psp/current/settings/details.html)
2. Turn on the PSP's WLAN switch. On the XMB, open **Settings → Network Settings → Infrastructure Mode → New Connection → Scan**. Select `PSPGPS`, enter the key if applicable, choose **Easy** address settings and save. Set the saved **connection name** to match the hotspot SSID exactly, including case. Run **Test Connection** and check that it obtains an IP address and lists the Mac's sharing address as **Default Router**. [PSP connection setup](https://manuals.playstation.net/document/en/psp/current/settings/standard.html) · [PSP connection test](https://manuals.playstation.net/document/en/psp/current/settings/connecttest.html)
3. With GPSemu registered and enabled for PSP Nav in ARK's `PLUGINS.TXT`, edit `ms0:/SEPLUGINS/GPSEMU/wifi.txt` on the Memory Stick. Put the saved connection name (`PSPGPS`) on the first line by itself. Use plain text with an LF line ending. Create the directory and file if needed. GPSemu looks up the saved connection name and uses the gateway assigned to that profile. [GPSemu Wi-Fi lookup](https://github.com/RegularRabbit05/GPSemu/blob/main/include/net.h)
4. From the PSP Nav repo root on the Mac, start the mock with a fixed Stanford position.

   ```sh
   python3 tools/gpsemu_mock.py --fixed 37.4275 -122.1697
   ```

   Keep the terminal running. If macOS asks whether Python may accept incoming connections, choose **Allow**. [Apple firewall guide](https://support.apple.com/en-us/guide/mac-help/mh34041/mac)
5. Launch PSP Nav on the PSP. Press **START**, select **GPS source**, and press **×** until it reads **USB**. Resume and look for `GPS 3D 8 sats` and the Stanford position. The Mac terminal should log `connect` and then repeated `request` lines. You can also set `backend = usb` in the `[gps]` section of the PSP's `config.ini`.

## Try a moving position

Supply a recorded or exported GPX track or route. Replace `data/sim/walk.gpx` with its path if that file is absent from your checkout.

```sh
python3 tools/gpsemu_mock.py --gpx data/sim/walk.gpx --pace walk
python3 tools/gpsemu_mock.py --gpx data/sim/walk.gpx --pace bike
```

Replay starts with the first client and runs at 5 km/h for `walk` or 18 km/h for `bike`, ignoring GPX timestamps. Position and elevation interpolate along each leg. The mock skips gaps between track segments and holds the final position at zero speed. Restart the mock to begin again.

```sh
python3 tools/gpsemu_mock.py --joystick 37.4275 -122.1697
```

In the mock's terminal, press **W/A/S/D** to move 5 m north/west/south/east. Press **Ctrl-C** to stop any mode. If you restart the mock and PSP Nav stays on its last fix, quit and reopen PSP Nav so GPSemu can reconnect.

By default the mock listens on all IPv4 interfaces, reports HDOP 1.2, and includes eight satellites. Set `--bind` to the Mac's sharing address to listen only there, `--hdop` to a positive value, or `--sats` to a count from 0 to 24. Keep the default `--port 52380` for the real PSP.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| The PSP cannot see or join the hotspot | Check the WLAN switch, 2.4 GHz channel, and security mode. If the Mac only offers WPA2/WPA3, share the Mac's upstream connection to an Ethernet port connected to a PSP-compatible access point in bridge mode. Let Internet Sharing provide DHCP and routing so the PSP still sees the Mac as its default router. |
| The PSP joins, but the terminal never logs `connect` | Compare the PSP's **Default Router** with the Mac's sharing address. Check the saved connection name against `wifi.txt`, confirm GPSemu is enabled for PSP Nav, and verify that the mock is listening on port 52380 with `--bind 0.0.0.0` or the sharing address. |
| The macOS firewall denied Python or no prompt appeared | Open **System Settings → Network → Firewall → Options** and allow incoming connections for the Python executable running the mock. Check whether **Block all incoming connections** is enabled. Relaunch PSP Nav and watch the terminal. [Apple firewall options](https://support.apple.com/en-us/guide/mac-help/-mh11783/mac) |
| The mock reports `Address already in use` | Check which process is listening with `lsof -nP -iTCP:52380 -sTCP:LISTEN`. Stop an earlier mock from its own terminal before restarting. |
| PSP Nav shows `No GPS`, or the map stays at an unexpected position | Check that PSP Nav is using **USB** and that the terminal logs repeated requests. Try the fixed Stanford position first and confirm the PSP has the matching map data. |

From the repo root, run the protocol and replay checks with `tools/.venv/bin/python -m pytest tools/tests/test_gpsemu_mock.py`.
