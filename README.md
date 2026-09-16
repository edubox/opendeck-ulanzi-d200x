***English** · [Español](README.es.md)*

# Ulanzi D200X plugin for OpenDeck

A **device plugin** for [OpenDeck](https://github.com/nekename/OpenDeck): it makes the
Ulanzi D200X show up as a normal deck inside OpenDeck, so any OpenDeck action
(from any plugin) can be dropped onto its keys, side buttons and dials.

This is not a stand-alone controller — it replaces the role of `ulanzi_manager`'s
daemon while OpenDeck is running. Run one or the other, not both.

## What it exposes

| Hardware | OpenDeck slot | Notes |
|---|---|---|
| 12 square screens (rows 1–2 and the first three of row 3) | Keypad 0–12 | 196×196 icons |
| the double-width screen (bottom right) | Keypad 13 | see below |
| — | Keypad 14 | unused: it is the right half of key 13 |
| the 2 small side buttons | Touchpoint 1 & 2 (Keypad 15/16) | buttons only, no display |
| the 3 rotary encoders | Encoder 0–2 | turn + press |
| — | Infobar 0 | a virtual slot with no display and no press: the home of the **Wide screen** action |

That is 14 screens in total, which is why the grid is declared as 5×3 with one
dead cell — OpenDeck can only describe rectangular grids, so the merged screen
occupies slot 13 and slot 14 is left empty on purpose. The device also declares
one *infobar*, the strip OpenDeck draws between the two side buttons for the
Stream Deck Neo. The D200X has no such display; the slot exists so that the
**Wide screen** action has a home on every layout that costs no key, and the
plugin paints the mode that instance selects on it.

### The double-width screen (slot 13)

What this screen shows is configurable. Drop the plugin's own **Wide screen**
action anywhere — the infobar slot between the side buttons is made for it, and
the dead slot 14 works too — and its property inspector offers:

| Mode | What the screen shows |
|---|---|
| **Clock** (default) | the clock built into the device |
| **System monitor** | the firmware's CPU / RAM / GPU gauges |
| **Action icon** | the icon of whatever action sits on slot 13 (letterboxed or stretched, see *fit* below); black while the slot is empty |
| **Off** | black |

The setting is global by default, and it is the only thing that decides what
the screen shows: it applies whether or not the **Wide screen** action is
sitting on slot 13, and whatever else is there. Each placed **Wide screen**
action can also override it **for its own layout** (*This layout* in the
property inspector): keep the system monitor on your main profile and let
another profile — a music layout with a now-playing key on slot 13, say —
switch the screen to **Action icon** whenever it is selected. The override
follows the profile, because OpenDeck replays the action's appear/disappear on
every switch; a profile without the action falls back to the global setting.

In **Action icon** mode the *fit* decides how the image lands on the 458×196
screen — two keys plus the gap between them, so wider than 2:1. **Letterbox**
(default) keeps its shape: a square icon sits centred with black bars either
side. **Stretch** hands the image to the firmware as it is, which draws it
across the whole screen — for plugins that compose a picture at 458:196 (about
2.3:1) and squeeze it into the square, since OpenDeck renders every key at
144×144 before it reaches a device plugin and nothing wider can get through.
The fit can be set globally and per layout like the mode.

That 144×144 is why the plugin upscales every icon to the 196×196 of a D200X
key, and why the wide screen gets 144 pixels of width stretched over 458. The
plugin therefore also tells OpenDeck the real sizes when it registers the
device (`key_size` and `key_sizes`, fields stock OpenDeck ignores). An OpenDeck
built with [plugin device key sizes](https://github.com/josbol/OpenDeck/tree/feat/plugin-device-key-size)
renders the keys at 196×196 and the wide screen as one 458×196 key spanning
two columns, so nothing is upscaled — and slot 14 disappears from its device
view, covered by the wide key. An action already placed there keeps working;
move it to the infobar slot to edit it.

What a press *does* is a separate matter, decided by OpenDeck as for any other
key: the screen fires `Keypad 13`, and the action you have placed on that slot
runs. So the system monitor with a shell command behind it is a perfectly
normal set-up — pick **Action icon** only when you would rather
see that action's icon than the clock or the gauges.

The device does not measure the host: the firmware draws whatever percentages
the last status update carried. The plugin samples `/proc/stat` and
`/proc/meminfo` for CPU and RAM, and `gpu_busy_percent` (amdgpu) or `nvidia-smi`
for the GPU — with neither available the GPU gauge stays at zero.

## Cosmetic limitations

Two things about the on-screen layout cannot be fixed from here, because a
device plugin can only declare `rows`, `columns`, `encoders`, `touchpoints`,
`infobars` and `type` — everything else is hardcoded in OpenDeck's frontend
(`src/components/DeviceView.svelte`):

* The two side buttons render full size in a row of their own, rather than at
  half size centred alongside the dials.
* The double-width screen shows as slot 13 plus an empty slot 14, rather than as
  one key spanning both cells and the gap between them (the OpenDeck build
  linked above draws it as one key).

Both are pure layout. `Key.svelte` already supports rectangular canvases and
scaling (it uses them for the Stream Deck Neo's infobar), so changing this would
mean patching and rebuilding OpenDeck, or an upstream feature request.

## Requirements

Python 3 with three packages:

```sh
# Arch / CachyOS
sudo pacman -S python-hidapi python-pillow python-websockets
# Debian / Ubuntu
sudo apt install python3-hid python3-pil python3-websockets
```

If you run OpenDeck as a Flatpak, install them **on the host**, not inside the
sandbox: the plugin re-launches itself on the host with `flatpak-spawn --host`,
because neither `/dev/hidraw*` nor `hidapi` is reachable from inside the sandbox.

## Device permissions (udev) — required

By default `/dev/hidraw*` is readable only by root, so **the plugin cannot see
the D200X until a udev rule grants access**. This is the single most common
reason for "the device does not show up in OpenDeck".

OpenDeck installs a `40-streamdeck.rules` of its own, but it does *not* help
here: it only covers Elgato's vendor ID (`0fd9`), not Ulanzi's (`2207`).

```sh
sudo cp 60-ulanzi-d200x.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules && sudo udevadm trigger
```

The rule is a single line, matching the form OpenDeck ships for its own devices:

```
KERNEL=="hidraw*", SUBSYSTEM=="hidraw", ATTRS{idVendor}=="2207", ATTRS{idProduct}=="0019", MODE="0660", TAG+="uaccess"
```

No `SUBSYSTEM=="usb"` rule is needed — `python-hidapi` uses the hidraw backend
(`libhidapi-hidraw.so`), so only the hidraw node is ever opened. Add one only if
you have deliberately built hidapi against libusb.

udev rules are applied when a device event fires, so **if the D200X was already
plugged in, unplug and replug it** (or reboot).

### Verifying

```sh
$ ls -l $(python3 -c "import hid;print(' '.join(d['path'].decode() for d in hid.enumerate(0x2207,0x0019)))")
crw-rw----+ 1 root root 243, 5 ... /dev/hidraw5
crw-rw----+ 1 root root 243, 6 ... /dev/hidraw6
```

The device exposes **two** hidraw interfaces and the rule matches both; the
plugin uses the first one. What matters is the trailing `+`: that is the
`uaccess` ACL giving your session read/write access. Confirm it with
`getfacl /dev/hidraw5` — you should see `user:<you>:rw-`.

`install.sh` performs this check for you and tells you if the node is not
writable.

If your system does not use systemd-logind, `uaccess` does nothing. Add
`GROUP="input"` to the rule and make sure you are in that group.

### Why not `MODE="0666"`

Plenty of guides use `MODE="0666"`, which works but makes the device
world-readable and world-writable — any local process can then read your key
presses and drive the screens. `TAG+="uaccess"` grants access only to the user
logged in at the local seat, which is both safer and the modern convention.

## Install

```sh
sudo cp 60-ulanzi-d200x.rules /etc/udev/rules.d/   # see above; do this first
sudo udevadm control --reload-rules && sudo udevadm trigger

./install.sh          # copy into OpenDeck's plugins directory
./install.sh --link   # symlink instead, for development
./install.sh --uninstall
```

Then restart OpenDeck.

`--link` only works with **Developer mode** enabled in OpenDeck's settings:
OpenDeck serves plugin icons and property inspectors from its own web server
and, outside developer mode, refuses any file that does not resolve inside its
plugins directory — a symlinked plugin shows a warning badge on its action and
an empty property inspector.

## How it works

OpenDeck renders each key to a JPEG data URL and pushes it with `setImage`. The
D200X does not accept per-key images: the firmware only takes a **ZIP bundle**
containing `manifest.json` plus every icon, written over raw HID in 1024-byte
packets. So the plugin:

1. Decodes each `setImage`, scales it to 196×196 (for the wide screen: composed
   on a 458×196 canvas and squeezed to 196×196, which the firmware stretches
   back) and caches it: as a JPEG when it is photo-like (cover art), as a
   256-colour PNG otherwise.
2. Sends one bundle per burst of updates (`FLUSH_QUIET`, `FLUSH_MAX`) and
   leaves at least `BUNDLE_MIN_GAP` after the previous one has gone out: a
   bundle hard on the heels of another loses cells.
3. Writes the ZIP so that no `0x00`/`0x7c` byte is the first byte of a packet —
   a firmware parsing bug the original daemon hits too. Each entry is deflated
   once and, where it would land such a byte on a packet start, slid along with
   a small unreferenced padding entry; a few checks per entry, milliseconds for
   a full page.

A page full of live keys (a clock, a system monitor) means a bundle every few
seconds, and anything the firmware repaints in that moment flickers. So when the
firmware is the one drawing the wide screen — clock or system monitor — that
cell gets no manifest entry at all, and the mode command goes out only when the
mode changes or a bundle has just painted the cell (which knocks the firmware
back to its default screen). Re-sending the clock mode on a timer makes the
firmware repaint the clock, which reads as a blink. The system monitor is the
exception: its gauges only show what the last command carried, so it is fed
fresh percentages every two seconds, and the firmware redraws the numbers
without blinking.

The device keeps time by itself, so seeding the clock once when it connects is
enough.

The firmware also expects to hear from the host regularly: left in silence for
a few minutes it decides OpenDeck has gone away and drops back to its own
standalone screens ([#1](https://github.com/edubox/opendeck-ulanzi-d200x/issues/1)).
Feeding the system monitor covers that; in every other mode the plugin
restates the brightness every two seconds instead — the one command that
cannot change what is on screen. OpenDeck only sends the brightness when it
changes, never at start-up, so the plugin reads its starting value from
OpenDeck's `settings.json` (and falls back to OpenDeck's default, 50).

Input reports are decoded on the same HID thread and forwarded as `keyDown` /
`keyUp` / `encoderChange` / `encoderDown` / `encoderUp`.

### Reconnect handling

While the D200X digests a large bundle it briefly resets its USB interface,
which is indistinguishable from an unplug. The HID worker therefore reopens the
handle silently and only reports a disconnect to OpenDeck after the device has
been missing for 30 seconds. On reacquire it re-sends its cached bundle rather
than asking OpenDeck to re-render — requesting a rerender on every reset is what
turned this into an infinite loop in an earlier attempt.

## Troubleshooting

**The device does not appear in OpenDeck.** In order of likelihood:

1. **Missing udev rule** — see [Device permissions](#device-permissions-udev--required).
   Remember to replug the device afterwards. This is by far the usual cause.
2. **Missing Python packages.** `install.sh` checks for these and names them.
3. **Plugin installed in the wrong directory.** A native OpenDeck reads
   `~/.config/opendeck/plugins/`, the Flatpak reads
   `~/.var/app/me.amankhanna.opendeck/config/opendeck/plugins/`. `install.sh`
   picks the one belonging to the OpenDeck that is running.

**The device appears but the screens stay blank.** Check the log for
`Pushed icon bundle`. If that line never appears, OpenDeck is not sending
images — right after an OpenDeck start that is a known race (the device
registered before OpenDeck's window was ready), which the plugin recovers from
by itself within about ten seconds (`No images from OpenDeck yet` in the log).
If it appears but the screens do not change, something else is talking to the
device — make sure `ulanzi_manager`'s daemon is not running.

**The device drops back to its own screens after a while.** The firmware has
given up on the host. Since 1.2.0 the plugin keeps it fed in every mode; if it
still happens, check the log for `heartbeat every 2s` after `Registered device`
and make sure nothing else is talking to the device.

**The screen flashes brighter when a dial turns.** The firmware turns the
backlight up to full whenever a dial moves. The plugin restates the brightness
right away, so it is only a flash; at an OpenDeck brightness of 100 there is
nothing to see. No command to switch it off is known.

**Only one process may drive the device.** If you have also installed another
D200-family device plugin (for example `com.glmagalhaes.ulanzi.d200.sdPlugin`),
disable one of them: they open the same hidraw node and overwrite each other's
screens. `install.sh` warns you if it finds one.

## Debugging

The plugin logs to stderr, which OpenDeck captures. The path depends on how
OpenDeck was installed:

```sh
# native package (opendeck-bin and friends)
tail -f ~/.local/share/opendeck/logs/plugins/com.ulanzi.d200x.sdPlugin.log
# Flatpak
tail -f ~/.var/app/me.amankhanna.opendeck/data/opendeck/logs/plugins/com.ulanzi.d200x.sdPlugin.log
```

Set `D200X_DEBUG=1` in the environment for verbose output.

## Protocol notes

| Command | Value | Purpose |
|---|---|---|
| `SET_BUTTONS` | `0x0001` | icon/manifest ZIP bundle |
| `SET_SMALL_WINDOW` | `0x0006` | wide screen mode: `0` stats, `1` clock, `2` image |
| `SET_BRIGHTNESS` | `0x000a` | 0–100; restated every 2 s as the keep-alive outside the system monitor |
| `SET_LABEL_STYLE` | `0x000b` | disabled here — OpenDeck bakes titles into the image |
| `IN_BUTTON` | `0x0101` / `0x0102` | key and dial input |

Hardware indices: screens `0–13`, side buttons `15`/`16`, dials `17`/`18`/`19`
(dial event byte: `0` release, `1` press, `2` turn left, `3` turn right).
