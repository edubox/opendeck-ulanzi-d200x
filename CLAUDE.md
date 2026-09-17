# CLAUDE.md

Working notes for this repository. Read this first — it is meant to make walking
the tree unnecessary for routine work.

## What this is

An **OpenDeck device plugin** for the Ulanzi D200X: it registers the hardware
with [OpenDeck](https://github.com/nekename/OpenDeck) so any OpenDeck action can
be dropped on its keys, side buttons and dials. It is not a standalone
controller.

The predecessor project — a standalone daemon plus PyQt GUI for the same device —
is a fork of [Tyaaa-aa/Ulanzi-Deck-Linux](https://github.com/Tyaaa-aa/Ulanzi-Deck-Linux),
checked out on some machines as `~/Proyectos/Ulanzi-Deck-Linux-edu` (not on
this one; clone upstream into the scratchpad instead). Its
`ulanzi_manager/device.py` is the reference implementation of the wire protocol.
Both drive the same USB device, so **only one may run at a time**.

Three other public efforts know more than it does and are
worth cloning when a protocol question comes up:

- [jcalado/companion-surface-d200](https://github.com/jcalado/companion-surface-d200)
  (`src/protocol.ts`, `src/zip-builder.ts`; ported from redphx/strmdck): the
  manifest key `SmallViewMode` for the `3_2` slot, a native 458×196 wide image,
  digital clock modes 200–203, `LOCKSCREEN`/`UNLOCKSCREEN` (`0x000f`/`0x0010`),
  `PARTIALLY_UPDATE_BUTTONS` (`0x000d`), the `0x0303` device-info report.
- [marcelobrake/ulanzi-linux](https://github.com/marcelobrake/ulanzi-linux)
  (`docs/protocol.md`, `src/ulanzi_linux/infrastructure/ulanzi_d200.py`): the
  firmware watchdog, and a `sentinel.txt` trick for a parser that may drop the
  last archive entry.

- [bitfocus/companion-surface-ulanzi-stream-controller](https://github.com/bitfocus/companion-surface-ulanzi-stream-controller)
  (`src/protocol.ts`, `src/instance.ts`): Companion's driver, D200X included;
  full bundle first, then `0x000d` for every change, 75 ms batching, no pacing.

Beyond what this plugin already sends, only `PARTIALLY_UPDATE_BUTTONS` has been
tried on the D200X here (gotcha 13).

Remote: `git@github.com:edubox/opendeck-ulanzi-d200x.git`, branch `main`.

## Layout

```
├── README.md / README.es.md          kept 1:1, English + Spain Spanish
├── CHANGELOG.md / CHANGELOG.es.md    same pairing
├── CLAUDE.md                         project memory; AGENTS.md is a symlink to it so opencode loads the same source
├── install.sh                        copies into the running OpenDeck's plugin dir
├── 60-ulanzi-d200x.rules             single udev rule, uaccess
└── com.ulanzi.d200x.sdPlugin/
    ├── manifest.json                 DeviceNamespace "ul", one action
    ├── launch.sh                     flatpak-spawn --host if present, else python3
    ├── d200x_plugin.py               everything: HID, images, websocket, stats
    ├── propertyInspector/widescreen.html   the only settings UI (bilingual)
    └── assets/{icon,widescreen}.png
```

`d200x_plugin.py` is the whole plugin. Its sections, in order: device/protocol
constants → image helpers (`render_icon`, `build_bundle`) → `SystemStats` →
`HidWorker` (the only thread that touches the handle) → `D200XPlugin` (websocket,
event handling, flushing) → entry point.

## Slot map

OpenDeck can only describe rectangular grids, so the device is declared 5×3 with
one dead cell. The mapping to hardware indices is the identity:

| OpenDeck | Hardware | Notes |
|---|---|---|
| Keypad 0–12 | screens 0–12 | 196×196 icons |
| Keypad 13 | the double-width screen | see below |
| Keypad 14 | — | phantom: the right half of key 13, never addressed |
| Keypad 15/16 | side buttons | declared as the 2 touchpoints |
| Encoder 0/1/2 | dials 17/18/19 | turn + press |
| Infobar 0 | — | virtual: no display, no press; the home of the Wide screen action, on which `_paint_infobar` draws the mode it selects (248×58 strip, `STRIP_STRINGS`, language from `-info`) |

`DEVICE_ID = "ulanzi-d200x"` and `manifest.json`'s `DeviceNamespace` must stay in
sync: OpenDeck looks the namespace up as `device_id[..2]`, and it must be exactly
two characters (`"ul"`).

`_send_register_device` also declares the displays: `key_size` 196×196 and
`key_sizes["13"]` 458×196 with `span` 2. Stock OpenDeck (≤ 2.14) ignores both
and renders every key on a 144×144 canvas (`Key.svelte`, `DeviceView.svelte`,
the JPEG forwarded untouched to a plugin device). The fork at
`~/source/OpenDeck` (github `josbol/OpenDeck`, branch
`feat/plugin-device-key-size`, offered upstream) honours them: keys render at
196×196, the wide key as one 458×196 cell fitted over two grid cells, and
slot 14 is not drawn — an action left there still gets `willAppear` but
cannot be edited. `render_icon` skips the resample when the image already
has the target size; `WIDE_NATIVE_ICON` (untested) would send the wide cell
its 458×196 picture unsqueezed.

## The wide screen (key 13)

One global setting, `{"wideMode": "clock" | "stats" | "icon" | "off",
"wideFit": "letterbox" | "stretch"}`, stored by OpenDeck in
`~/.config/opendeck/settings/com.ulanzi.d200x.sdPlugin.json` and edited from
the **Wide screen** action's property inspector (`com.ulanzi.d200x.widescreen`).
The setting alone decides what the screen *shows*, wherever that action sits
(the user keeps it on the infobar slot since 2026-09-05, on the dead slot 14
before; the fork hides 14 behind the wide key). Since 1.3.0 a placed instance's own
settings (same two keys, delivered with `willAppear` / `didReceiveSettings`,
withdrawn by `willDisappear`) override the global values while it is visible,
the last instance to appear winning: OpenDeck replays those events on every
profile switch, so the override follows the layout. `_wide_setting` and
`_wide_fit` are properties resolving instance-then-global; `_wide_changed`
re-fits the cached raw wide image (`_wide_raw`) and applies the mode only when
the effective pair actually changed. The fit matters in `icon` mode only:
`letterbox` fits the image into a 458×196 canvas keeping its shape and
squeezes that to the 196×196 icon the firmware takes for the cell,
`stretch` squeezes the image as it is — a plugin that composes a picture at
458:196 and squeezes it into OpenDeck's 144×144 square (OpenDeck's frontend
draws every key on a square canvas and sends a JPEG, so nothing wider ever
arrives) gets it back at full width. The screen really is 458×196 — two cells
plus the gap between them, not 2×196 — and the firmware stretches the cell's
icon across all of it; until 1.3.0 the canvas was 392 wide and a square icon
came out 17 % too wide. companion-surface-d200's native 458×196 image with
`SmallViewMode` is untested here and brings no detail back under stock
OpenDeck, whose 144×144 is the bottleneck; under the fork that renders the
wide key at 458×196 it is the experiment worth running (`WIDE_NATIVE_ICON`).

Since 1.3.0 every bundle names only the cells whose icon differs from what the
device shows (`_painted`, cleared on every connect so the first bundle paints
all); a cell left out is left alone. One live key is therefore a one-icon
bundle, and the wide cell is repainted -- and the window mode restated behind
it -- only when its own picture changed. The picture on the wide cell still
flashes the firmware's default screen for the duration of that repaint, which
is why a plugin feeding it should avoid anything that ticks. The trade-off of
the diff: a cell the firmware loses (it fumbles big bundles now and then) has
no later bundle to heal it — static keys went missing after layout switches,
seen 2026-09-01. Hence the **verify repaint**: a bundle painting
`VERIFY_REPAINT_CELLS`+ cells (a layout switch), or a silent HID reacquire
(a firmware reset), arms a one-shot repaint of every square cell
`VERIFY_REPAINT_DELAY` after things settle (`_verify_pass` keeps it from
re-arming itself; the wide cell is left out so it never blinks).

Icons are dithered 256-colour palette PNGs (`ICON_PALETTE`; RGB doubles the
bytes for cover art), except photographic ones: an image with at least
`JPEG_MIN_COLOURS` (8000) distinct colours goes in as a JPEG (`JPEG_ICONS`,
quality 80, never the wide cell), a third to a half of the bytes. Measured
2026-09-16: keys of text, symbols and bars stay under ~4000 colours at
196×196, cover art is above ~11000; a page of covers went from ~320 to
~180 KiB.

Timing, tuned 2026-09-16 on a scrolling row of covers and on layout switches:

- **One bundle per burst.** The flush comes `FLUSH_QUIET` (0.1 s) after the
  last image, but no later than `FLUSH_MAX` (0.4 s) after the first. OpenDeck
  delivers a layout switch over up to ~0.3 s and one tick of a scrolling row
  as ~10 images over ~0.1 s. The old 0.15 s debounce restarted on every image
  and held a spinning dial back until it stopped; a fixed 0.12 s window from
  the first image split layout switches into several bundles, which lost cells.
- **`BUNDLE_MIN_GAP` (0.5 s)** after the previous bundle finished going over
  the wire (`HidWorker.bundle_written`); the bundle is built after the wait, so
  it carries the newest images. A write blocks while the device is not taking
  data, often 0.5–1 s ("Bundle write blocked" in the log), and that is what
  paces big bundles. Bundles 0.04–0.23 s apart lost cells: keys stayed black
  until their picture changed, since `_painted` believed them painted. There is
  no fixed decode time to wait out instead: after a 2.2 s gap writes still
  blocked, and everything reacted slowly. The size-scaled wait before this
  (0.4–1.5 s at 100 KiB/s) made a scrolling row lag and stutter.

Each "Pushed icon bundle" line reports how long OpenDeck took to deliver the
images behind it: that, not the plugin, is where a layout switch spends its
time (one canvas render + IPC per key, ~40 ms each, twice if the plugin re-sends
an image OpenDeck already holds).
What a press *does* is OpenDeck's business: key 13 fires `keyDown`/`keyUp` and
whatever action is placed there runs, so `stats` plus a shell command on key 13
is the intended combination. Until 1.2.0 another action on key 13 forced image
mode and showed its icon; `icon` is now the mode that does that.

`clock` → firmware mode 1, `stats` → mode 0 fed real percentages, `icon` →
mode 2 with the cached icon for key 13 (black if none), `off` → mode 2 with a
black icon. The device measures nothing itself: the CPU/RAM/GPU gauges draw
whatever the last `SET_SMALL_WINDOW` carried, sampled from `/proc/stat`,
`/proc/meminfo` and `gpu_busy_percent`/`nvidia-smi`. It does keep its own time,
so the clock is seeded once and left alone.

The firmware also has a **host watchdog**: a few minutes of silence and it
drops back to its standalone screens (issue #1). `_heartbeat_loop` therefore
sends something every `HEARTBEAT_INTERVAL` (2 s): the gauges in `stats` mode,
`SET_BRIGHTNESS` at the current value in every other mode, because restating
the small-window mode repaints and blinks. OpenDeck never sends the brightness
at registration, so `opendeck_brightness()` reads it from
`<config>/opendeck/settings.json`. OpenDeck starts the plugin with its
directory as cwd and the kernel resolves that, so under `--link` the plugin
runs from the checkout and cannot find the config dir from its own path: it
tries the copy-install location, `$XDG_CONFIG_HOME/opendeck` and the Flatpak
dir, accepting the one whose `plugins/` entry resolves to the running code.
Default 50.

## Hardware protocol

VID `0x2207`, PID `0x0019`, raw HID, 1024-byte packets: header `7c 7c`, command
big-endian at 2:4, length little-endian at 4:8, data from 8. The first packet of
a transfer carries 1016 data bytes, the rest are raw 1024-byte chunks.

| Command | Value | Purpose |
|---|---|---|
| `SET_BUTTONS` | `0x0001` | the ZIP bundle: `manifest.json` + icons, keys `"{col}_{row}"` |
| `SET_SMALL_WINDOW` | `0x0006` | `mode\|cpu\|mem\|HH:MM:SS\|gpu` |
| `SET_BRIGHTNESS` | `0x000a` | 0–100; doubles as the heartbeat |
| `SET_LABEL_STYLE` | `0x000b` | forced `ShowTitle: false` — OpenDeck bakes titles into the image |
| `IN_BUTTON` | `0x0101`/`0x0102` | input; dial byte: 0 release, 1 press, 2 left, 3 right |

The firmware cannot take per-key images — only the whole ZIP bundle — and it
mis-parses a bundle when a `0x00` or `0x7c` byte is the first byte of a packet
(`packet_starts`: offsets 1016, 2040, …). `build_bundle` therefore writes the
ZIP itself (`_zip_entry` / `_zip_central`, deflate, same field values as
`zipfile`) and `_layout_bundle` places the entries by depth-first search:
an entry that would put a bad byte on a packet start gets an unreferenced
`pad/N` entry in front of it whose length moves it; when a packet start falls
into a pad's own header (fixed zero bytes: version, flags, size high bytes…)
no length helps and the search backtracks to re-pad the previous entry. The
manifest is always the last entry and is laid out together with the central
directory behind it. Until 1.3.0 this was a loop re-deflating the whole
bundle with a random `dummy.txt` up to 200 times — seconds for a page of
covers, and a few percent of bundles still went out malformed.

## Install / test loop

OpenDeck on this machine is the **native** package (`opendeck-bin`,
`/usr/bin/opendeck`), not the Flatpak. Do not assume otherwise.

```sh
./install.sh                                  # --link only with Developer mode on, see gotcha 10
pkill -f '^/usr/bin/opendeck'; sleep 3
setsid nohup /usr/bin/opendeck --hide >/dev/null 2>&1 </dev/null &
tail -f ~/.local/share/opendeck/logs/plugins/com.ulanzi.d200x.sdPlugin.log
```

A restart of OpenDeck is required for manifest changes *and* for plugin code
changes (OpenDeck does not respawn a killed plugin).

| What | Where |
|---|---|
| plugin directory | `~/.config/opendeck/plugins/` |
| plugin log | `~/.local/share/opendeck/logs/plugins/<uuid>.log` |
| OpenDeck's own log | `~/.local/share/opendeck/logs/opendeck.log` (UTC) |
| global settings | `~/.config/opendeck/settings/<uuid>.json` |
| profile / placed actions | `~/.config/opendeck/profiles/ulanzi-d200x/Default.json` |
| property inspector webserver | `http://localhost:57118/<abs-path>\|opendeck_property_inspector` |

Python dependencies are **system packages**, not a venv:
`python-hidapi python-pillow python-websockets` (Arch names).

Protocol or event questions about OpenDeck are answered from its source, not
from memory:

```sh
curl -sL https://github.com/nekename/OpenDeck/archive/refs/tags/v2.13.1.tar.gz | tar xz
```

Useful entry points there: `src-tauri/src/shared.rs` (`DeviceInfo`, `Action`,
`ActionContext`), `src-tauri/src/events/inbound/` (what a plugin may send),
`src-tauri/src/plugins/manifest.rs` (manifest schema) and
`src/components/DeviceView.svelte` (the fixed layout).

## Device permissions

One udev rule, hidraw only:

```
KERNEL=="hidraw*", SUBSYSTEM=="hidraw", ATTRS{idVendor}=="2207", ATTRS{idProduct}=="0019", MODE="0660", TAG+="uaccess"
```

`python-hidapi` links `libhidapi-hidraw.so`, so no `SUBSYSTEM=="usb"` rule is
needed. Rules apply on a device event: replug after installing. The docs assume a
clean system — no prior D200 tooling installed.

## Conventions

- Code and code comments in English; user-facing docs in both English and Spain
  Spanish, kept structurally identical (`README.md` ↔ `README.es.md`, same for
  the changelogs). Check internal anchors: GitHub turns " — " into `--`.
- Comments explain *why*, not what. Match the density already in the file.
- Verify before claiming: run it, paste the real output.
- Every user-visible change gets a `CHANGELOG.md` + `CHANGELOG.es.md` entry, and
  a `Version` bump in `manifest.json`.
- Do not commit or push unless asked.

## Gotchas already paid for

1. **The install is native, not Flatpak** — an entire session was lost to this.
2. **Only one D200 plugin may be enabled.** `com.glmagalhaes.ulanzi.d200.sdPlugin`
   claims the same hidraw node and re-registers the device as a plain 5×3 with no
   encoders; that is why dials and side buttons once "did not exist".
3. **`registerDevice` before the websocket is open is silently dropped** — start
   the HID worker only after `registerPlugin` has been sent.
4. **Never answer a firmware reset with `rerenderImages`.** The D200X resets its
   USB interface while digesting a bundle; treat it as a reconnect, replay the
   cached bundle, and only report a disconnect after 30 s of absence.
5. **Anything repainted while the firmware owns the wide screen flickers.** With
   live keys a bundle goes out every few seconds, so in clock/stats mode key 13
   gets no manifest entry (`build_bundle(..., omit=)`) and the mode command
   goes out only when the mode changes or a bundle has painted the cell —
   except in stats mode, where the 2 s heartbeat carries it with fresh gauges
   (the firmware redraws the numbers, not the screen); in every other mode the
   heartbeat is the brightness. **But the cell still has to be
   blanked once** (`_wide_painted`): the
   firmware draws over that cell without clearing it, so a cell nobody paints
   keeps showing whatever is behind — the boot logo after a power cut, or the
   icon of an action that used to be there. Once at connect, never on a push.
   Image mode follows the same rule: the cell is named only when the icon on
   it changes (`_wide_painted` remembers what went out), so live keys
   elsewhere never make it blink.
   **And a bundle that names the cell drops the firmware out of clock/stats
   mode**, back to its default gauges frozen at whatever the last
   `SET_SMALL_WINDOW` carried — so the mode has to be restated behind any bundle
   that paints it, image mode included (until 1.2.0 the restate skipped mode 2
   and the frozen gauges sat on top of the icon). Sending it only on a mode
   *change* is not enough: at connect
   the mode already matches, so nothing gets sent and the blanking bundle wins.
   Untested lead: companion-surface-d200 always names the cell *with*
   `SmallViewMode` set to the current mode, which may be exactly why a bundle
   without it drops the mode — ours carries no such key.
6. **A plugin's only settings UI is an action's property inspector.** OpenDeck
   has no plugin-level settings page; `HasSettingsInterface` merely sends the
   plugin a `showSettingsInterface` event that it must handle by drawing its own
   window. From a property inspector, `set`/`getGlobalSettings` take
   `context: inPropertyInspectorUUID`; from the plugin, the plugin UUID.
7. Two cosmetic requests are impossible from a plugin (half-size side buttons on
   the dial row; key 13 drawn as one wide key): the layout is hardcoded in
   OpenDeck's `DeviceView.svelte`/`Key.svelte`.
8. **The firmware drops a silent host** (issue #1). In clock/off mode the
   device fell back to its own screens after a few minutes; an ordinary action
   on key 13 — image mode, nothing left to push — "locked up" the same way.
   Any command resets the watchdog, but `SET_SMALL_WINDOW` is not silent (it
   repaints, see #5) and brightness is. Never remove the heartbeat.
9. **OpenDeck tells a plugin the brightness only on change and on sleep/wake**,
   never the configured value at `registerDevice` (the one thing it may send
   then is a 0, when sleep-on-lock is active and the screen is locked), and
   the `deviceBrightness` inbound event is accepted only from its own starter
   pack. Hence the settings-file read, at every connect; OpenDeck saves that
   file by renaming, so `settings.json.bak` is the fallback mid-save.
10. **`--link` needs OpenDeck's Developer mode** (the checkbox in Settings,
    i.e. `"developer": true` in `~/.config/opendeck/settings.json`; the user
    turned it on 2026-08-24, so `--link` is the install here now).
    `plugins/webserver.rs` canonicalizes every request and answers 403 for
    anything outside the plugins dir, so a symlinked plugin gets a yellow
    warning badge on its action (the icon) and a blank property inspector,
    while the plugin process itself runs fine. Copy-install otherwise. Also,
    OpenDeck launches the plugin from the *resolved* directory, see
    `opendeck_brightness()`.
11. **OpenDeck may never draw a device registered during its own start-up.**
    Key images come from the webview (`Key.svelte` → `update_image`); the
    device list and `rerenderImages` reach it as window events, and Tauri's
    `listen()` registers asynchronously, so a device registered in OpenDeck's
    first second can be missed for good — seen 2026-08-24: a 0-icon bundle,
    then silence for minutes, keys black. `_nudge_images` re-asks after 5 s
    and re-registers the device after 10 s; it stops at the first image.
    Bounded, unlike gotcha 4.
12. **The firmware keeps no icon files between bundles.** A manifest that names
    an icon sent in an earlier bundle, without carrying it again, paints the
    cell black — tried 2026-09-16, to shrink a scrolling row's bundle to its
    one or two new covers. Every named icon travels in its bundle.
13. **`PARTIALLY_UPDATE_BUTTONS` (`0x000d`) is no faster.** The same ZIP is
    accepted without resets, but only cells whose icon *file name* is new to
    the firmware are repainted (a cover moved one cell over keeps its name and
    stays put), and a bundle that repainted one cell took as long as ever. The
    time goes into receiving and unpacking the bundle, not into painting. No
    reply report follows a bundle either (watched for 3 s), so blocked writes
    are the only sign of a busy device.
14. **Turning a dial turns the backlight up to full** until the next brightness
    command. `_on_hid_input` answers every dial event with the brightness,
    which cuts it to a flash; at OpenDeck brightness 100 nothing shows. No
    command to switch it off is known.

## Subagents

Five task-specific subagents, mirrored for both tools so either can drive the
same workflow. Spawn them only when asked to.

- **Claude Code:** `~/.claude/agents/*.md` — tiers map to `haiku` / `sonnet` /
  `opus`. Session default is `opus` with `effortLevel: high`.
- **opencode:** `~/.config/opencode/agents/*.md` — same five agents under the
  GLM family: `glm-5-turbo` / `glm-4.7` / `glm-5.2`.

| Agent | Tier | Use it for |
|---|---|---|
| `scout` | fast | "where does X live", read-only sweeps, path lists |
| `implementer` | mid | a change that is already decided; mechanical refactors; tests |
| `doc-writer` | mid | READMEs and the EN/ES pair |
| `deep-debugger` | strong | unknown causes, timing/USB/protocol weirdness, design trade-offs |
| `reviewer` | strong | reviewing a diff before commit; reports, does not fix |
