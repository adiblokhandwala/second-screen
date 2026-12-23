# Tablet Screen

Uses an Android tablet as a real second monitor for Ubuntu, over the USB cable, at 2560x1600 and 90 Hz.
Made for a Samsung Tab S9 FE+ and a laptop with an NVIDIA graphics card. Works in GNOME and Plasma, on Wayland.

## Install

```bash
sudo apt install adb python3-gi gir1.2-soup-3.0 gir1.2-gstreamer-1.0 gstreamer1.0-pipewire gstreamer1.0-gl gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-plugins-bad libei1
```

Plasma also needs `kscreen-doctor` (package `libkscreen-bin`), which normally comes with it.

From this folder:

```bash
install -D -m 755 tabscreen.py ~/.local/bin/tabscreen
```

```bash
install -D -m 644 tabscreen.desktop ~/.local/share/applications/tabscreen.desktop
```

`tabscreen.desktop` contains the full path `/home/adib/.local/bin/tabscreen`. Change it for another user name.

## Use

1. Turn on USB debugging on the tablet, plug it in, and tap Allow.
2. Open **Tablet Screen** from the app menu. Keep its window open; closing it turns the screen off.

- In Plasma, approve the sharing box the first time: choose the virtual screen and tick the box to remember it.
- Position, scale and rotation are set in the normal display settings and remembered.
- Touch and pen are on by default. Right-click the icon and choose **Start without touch** to turn them off.
- Chrome's "to exit full screen" message blocks taps at the bottom middle for the first few seconds.
- `tabscreen --stats` shows the frame rate and delay. `tabscreen --help` lists all options.

## Good to know

- Video stays on the cable: the script listens on 127.0.0.1 only and uses a new random token each run.
- While running, it holds the tablet's refresh rate at the target, and puts the setting back on exit.
- Settings are kept in `~/.config/tabscreen.json` (GNOME layout) and `~/.config/tabscreen-plasma.json`
  (Plasma's sharing permission; private, so don't commit it).
