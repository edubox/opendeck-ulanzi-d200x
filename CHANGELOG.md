***English** · [Español](CHANGELOG.es.md)*

# Changelog

## Unreleased

### Changed

- **Faster scrolling and layout switches.** Cover art and other photo-like keys
  go to the device as JPEG instead of 256-colour PNG: a third to a half of the
  bytes, and they look better. Keys of text and symbols stay PNG. Updates go out
  as one bundle per burst, at most 0.4 s after its first image, instead of
  after 0.15 s of quiet that a turning dial never leaves; the next bundle waits
  for the previous one to go out plus half a second, instead of up to 1.5 s
  scaled by its size. A layout switch still goes out as a single bundle: bundles
  sent close behind each other lose keys, which then stay black.
- **The flash when a dial turns is shorter.** The firmware turns the backlight
  up to full whenever a dial moves, until it is told the brightness again; the
  plugin now does that at once instead of at the next heartbeat. At an OpenDeck
  brightness of 100 there is nothing left to see.

- **No verify repaint after a layout switch.** The full repaint that followed
  every bundle painting most of the screen, three seconds later, is gone; it
  kept the device decoding for about a second right when the next press tends
  to come, and only a firmware reset (a silent HID reacquire, which still
  triggers the repaint) has been seen to lose cells. A switch back to the
  previous layout no longer waits behind it.

## 1.3.0 — 2026-08-28

### Added

- **The wide screen can be set per layout.** Every placed **Wide screen** action
  now has a *This layout* setting that overrides the global mode while the
  profile it sits on is shown — the system monitor on the main layout, a
  plugin's now-playing picture on a music layout — and follows profile
  switches. Profiles without the action keep the global setting.
- **A fit for images on the wide screen.** *Letterbox* (the unchanged default)
  keeps a square icon square, with black bars either side; *Stretch* passes the
  image to the firmware untouched, so a plugin that composes a picture at the
  screen's 458:196 and squeezes it into the 144×144 square OpenDeck sends gets
  it back at full width. Letterbox now also keeps the shape of non-square
  images instead of squashing them to a square first.

- **The plugin declares its real key sizes to OpenDeck.** The device is
  registered with `key_size` 196×196 and the wide screen as a 458×196 key
  spanning two columns. Stock OpenDeck ignores the fields and keeps sending
  144×144; an OpenDeck with [plugin device key sizes](https://github.com/josbol/OpenDeck/tree/feat/plugin-device-key-size)
  renders at those sizes, so nothing is upscaled, and hides slot 14 behind the
  wide key.
- **A home for the Wide screen action that costs no key.** The device declares
  an *infobar* slot — the strip OpenDeck draws between the two side buttons for
  the Stream Deck Neo; on the D200X it has no display and no press. The
  **Wide screen** action can sit there on every layout, and its icon there
  shows the mode it selects and whether that is the layout's own or the global
  value. The dead slot 14 still works, on OpenDeck builds that show it.

### Fixed

- **A square icon on the wide screen came out 17 % too wide.** The screen is
  458×196, not 392×196: it spans two keys *and* the gap between them, and the
  firmware stretches whatever it is given across all of it. *Letterbox* now
  composes on a 458-wide canvas, so a square icon is square again; a picture
  meant for *Stretch* should be composed at 458:196 (about 2.3:1), not 2:1.

### Changed

- **Bundles carry only the cells that changed.** A key that updates every few
  seconds — a now-playing screen, a clock — used to re-send all fourteen icons
  (hundreds of KiB), which the device decodes slowly and answers with a USB
  reset; now it is one icon of a few dozen KiB. The rule the wide cell already
  followed applies to every cell: named in a bundle only when its picture
  changed, left alone otherwise. A reconnect still repaints everything. And
  because a cell the firmware loses would now stay wrong until its picture
  next changed, a bundle that repaints most of the screen — a layout switch,
  the kind the firmware sometimes fumbles — is followed a few seconds later by
  one bundle that repaints every square cell.
- **Bundles are laid out, not retried.** The firmware trips on a `0x00`/`0x7c`
  byte at the start of a packet; the plugin used to rebuild the whole ZIP with a
  random padding up to 200 times until none landed there — seconds for a page
  of covers, and a few percent of bundles still went out malformed. The ZIP is
  now written by hand and each entry is slid into a clean position with a small
  padding entry (backtracking when a padding's own header is what lands on the
  packet start): milliseconds, always clean.
- **Smaller icons, shorter waits.** Icons go into the bundle as dithered
  256-colour palette PNGs (about half the bytes of RGB for cover art), the
  wait between bundles scales with the size of the previous one (0.4 s after a
  single icon, 1.5 s after a full page) instead of a flat 1.5 s, and a burst
  of images is flushed 0.15 s after its last one instead of 0.35 s. The log
  line for a bundle now says how long OpenDeck took to deliver its images.

## 1.2.0 — 2026-08-24

### Added

- **An action on the wide screen no longer hides the clock or the system
  monitor.** The wide screen setting now decides what that screen *shows*, full
  stop; a press always goes to whichever action OpenDeck has on key 13. So the
  system monitor and a shell command can share the key. To see the action's own
  icon instead, pick the new **Action icon** mode — which is what used to
  happen on its own, and is the one behaviour change: whichever other mode is
  selected, an action already sitting on the wide key keeps working but its
  icon gives way to that display (the clock, by default) until **Action icon**
  is chosen.

### Fixed

- **The device dropped back to its own screens after a few minutes** in clock,
  off and image mode
  ([#1](https://github.com/edubox/opendeck-ulanzi-d200x/issues/1)). The
  firmware treats a silent host as a departed one, and only the system monitor,
  fed every two seconds, kept it convinced — which is also why an ordinary
  action placed on the wide key seemed to lock the device up after a while.
  Restating the wide screen mode is not an option (that repaints the clock and
  blinks; see 1.1.0), so every other mode now restates the brightness every two
  seconds instead, the one command that cannot change what is on screen.
  OpenDeck never tells a plugin the brightness at start-up, only when it
  changes, so the starting value is read from OpenDeck's own `settings.json`
  (falling back to OpenDeck's default, 50); one side effect is that the device
  now adopts OpenDeck's brightness when it connects, as Elgato decks always
  have.
- **Blank keys after OpenDeck started.** OpenDeck renders key images in its
  window and tells it about new devices with window events; a device that
  registers while that window is still loading — a plugin start-up race, so
  it depends on the day — is never drawn. The plugin now asks for its images
  again five seconds after registering if none have arrived, and re-registers
  the device if that does not help either.
- **A frozen system monitor drawn over the wide screen's icon.** Any bundle
  that paints the wide cell drops the firmware back to its default gauges,
  frozen at the last values sent, on top of whatever was painted; 1.1.3
  restated the mode behind such a bundle for the clock and the system monitor
  only, so in image mode — an action's icon, or off — the gauges stayed. The
  mode is now restated behind every bundle that paints the cell.

### Changed

- The **Wide screen** property inspector no longer warns when the action is not
  on the wide key: the action does the same wherever it sits, and the dead slot
  14 is as good a home as any.
- `install.sh --link` now warns when OpenDeck's developer mode is off. Without
  it OpenDeck refuses to serve a symlinked plugin's files, which shows as a
  warning badge on the action and an empty property inspector.
- `install.sh` honours `XDG_CONFIG_HOME` when looking for a native OpenDeck.

## 1.1.3 — 2026-08-05

### Fixed

- **The wide screen came up as a frozen system monitor.** With the clock
  selected, the device started on its own default screen — the gauges, stuck at
  zero — until the setting was changed and changed back. The black background
  1.1.2 lays down at connect is a bundle that names the wide cell, and painting
  that cell drops the firmware out of clock and stats mode; the mode was only
  ever sent when it *changed*, so nothing put it back, and the zeros were
  whatever that one command had carried. The mode is now restated behind any
  bundle that paints the cell.
- The wide screen mode now appears in the plugin log, which said nothing about
  it before.

## 1.1.2 — 2026-08-01

### Fixed

- **Occasional flicker of the whole device.** The firmware mis-parses a bundle
  when a `0x00` or `0x7c` byte lands on a 1024-byte packet boundary, so the
  bundle is rebuilt with different padding until the layout is clean — but it
  gave up after 31 tries and sent the malformed bundle anyway. A page with live
  keys bundles ~217 KiB, which puts ~216 bytes on a boundary and leaves barely
  8% of layouts clean, so roughly one push in thirteen went out malformed: with
  a bundle every three seconds, a visible glitch about once a minute. The
  search now runs up to 200 tries, which costs nothing in the common case
  (about twelve tries are needed) and makes giving up vanishingly unlikely.

## 1.1.1 — 2026-08-01

### Fixed

- **The wide screen kept whatever was behind the clock.** The firmware draws the
  clock and the gauges over that cell instead of clearing it first, and 1.1.0
  stopped naming the cell in the bundle in order to kill the flicker — so
  nothing was clearing it either. After the device had been unplugged from the
  mains its boot logo stayed visible behind the time; the icon of an action that
  used to sit on the key did the same. The plugin now lays down a black
  background the first time it takes the cell over, and goes back to leaving it
  alone afterwards, so the flicker does not come back.

## 1.1.0 — 2026-07-31

### Added

- **Configurable wide screen.** A new **Wide screen** action
  (`com.ulanzi.d200x.widescreen`) with a property inspector that chooses what the
  bottom-right double key shows: the device's built-in **clock** (default), a
  **system monitor**, or **off** (black). The choice is a plugin-wide setting, so
  it also governs the key while it is empty; dropping any other action there
  still shows that action's icon. The inspector is in English or Spanish
  depending on OpenDeck's language.
- **Real CPU / RAM / GPU figures** behind the system monitor, sampled from
  `/proc/stat`, `/proc/meminfo` and `gpu_busy_percent` (amdgpu) or `nvidia-smi`.
  The gauges previously received hardcoded zeroes, because the device measures
  nothing itself and only draws what it is sent.

### Fixed

- **Wide screen flicker.** Every cell named in a bundle's `manifest.json` is
  repainted when that bundle lands, so the clock was being overdrawn — and
  briefly showing what was underneath — on every push, which with live keys on
  the page meant every few seconds. The cell is now left out of the bundle
  entirely whenever the firmware is the one drawing it.
- **Clock blink.** The wide-screen mode was restated every two seconds, and each
  command made the firmware repaint. It is now sent only when the mode actually
  changes; the device keeps time on its own.

### Changed

- `install.sh` no longer copies `__pycache__` into the plugin directory.

## 1.0.0

Initial release: the D200X registers with OpenDeck as a 5×3 device — 14 screens
(the bottom-right pair is a single double-width screen), the two side buttons as
touchpoints and the three dials as encoders — with icons packed into the ZIP
bundle the firmware expects, USB reconnects absorbed silently, and a single udev
rule for hidraw access.
