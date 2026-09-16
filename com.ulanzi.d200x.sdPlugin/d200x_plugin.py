#!/usr/bin/env python3
"""OpenDeck device plugin for the Ulanzi D200X.

Exposes the D200X to OpenDeck as a device with:

    * 14 LCD keys  -- a 5x3 grid where the last two cells of the bottom row are
      a single, double-width screen (device index 13).
    * 2 side buttons (device indices 15/16), reported to OpenDeck as touchpoints.
    * 3 rotary encoders (device indices 17/18/19), reported as encoders.

OpenDeck grid position -> D200X hardware index is the identity mapping:

    Keypad  0..12  -> screens 0..12          (rows 1 and 2, plus 10/11/12)
    Keypad  13     -> the double-width screen
    Keypad  14     -> unused (right half of the double-width screen)
    Keypad  15/16  -> the two small side buttons  (touchpoints 1 and 2)
    Encoder 0/1/2  -> dials 17/18/19

OpenDeck renders every key to a 144x144 JPEG data URL and pushes it with
`setImage`; the plugin batches those into a single ZIP bundle (the only way the
D200X accepts icons) and writes it over raw HID.

The double-width screen shows the clock, the system monitor, the icon of the
action on key 13, or nothing: a global setting that every placed "Wide screen"
action may override for the layout it sits on.
"""

from __future__ import annotations

import argparse
import asyncio
import glob
import hashlib
import io
import json
import logging
import os
import queue
import random
import shutil
import struct
import subprocess
import sys
import threading
import time
import zipfile
import zlib
from base64 import b64decode, b64encode
from typing import Dict, List, Optional, Tuple

try:
    import hid
except ImportError:  # pragma: no cover - reported at runtime
    hid = None

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # pragma: no cover - reported at runtime
    Image = None

try:
    import websockets
except ImportError:  # pragma: no cover - reported at runtime
    websockets = None


# --------------------------------------------------------------------------- #
# Device constants
# --------------------------------------------------------------------------- #

VENDOR_ID = 0x2207
PRODUCT_ID = 0x0019

PACKET_SIZE = 1024
CHUNK_DATA = 1016  # payload bytes carried by the first packet
HEADER = b"\x7c\x7c"

CMD_SET_BUTTONS = 0x0001
CMD_SET_SMALL_WINDOW = 0x0006
CMD_SET_BRIGHTNESS = 0x000A
CMD_SET_LABEL_STYLE = 0x000B
CMD_IN_BUTTON = 0x0101
CMD_IN_BUTTON_ALT = 0x0102

ICON_SIZE = 196          # native icon resolution of a single screen
# The wide screen is 458x196: two cells plus the gap between them, not 2x196.
# The firmware takes a 196x196 icon for the cell and stretches it across all
# of it, so a wide picture is composed at 458x196 and squeezed to the square.
WIDE_ICON_WIDTH = 458
# Untested lead: hand the wide cell its 458x196 picture as it is, instead of
# the 196x196 icon the firmware is known to stretch. companion-surface-d200
# does so with `SmallViewMode` in the manifest entry; whether the D200X takes
# it without is unknown. Only worth trying under an OpenDeck that renders the
# wide key at 458x196 (see _send_register_device).
WIDE_NATIVE_ICON = False

# The firmware mis-parses a bundle when a 0x00 or 0x7c byte is the first byte
# of a packet (after the header packet), so entries are laid out one by one
# and slid, with a small unreferenced padding entry, until none of their bytes
# sits on a packet start. Padding lengths tried per entry: 1024 covers every
# shift, the rest is slack for deflate's framing.
BUNDLE_MAX_PAD = 1400
BUNDLE_BAD_BYTES = (0x00, 0x7C)

# Small-window (double-width screen) modes understood by the firmware.
WINDOW_MODE_STATS = 0
WINDOW_MODE_CLOCK = 1
WINDOW_MODE_IMAGE = 2

# What the wide screen shows. Stored in the plugin's global settings and edited
# from the "Wide screen" property inspector. The setting alone decides what is
# drawn there: a press goes to whichever action OpenDeck has on the key no
# matter what is on screen, so the gauges with a shell command behind them is
# a perfectly good combination.
WIDE_SETTING = "wideMode"
WIDE_MODES = {
    "clock": WINDOW_MODE_CLOCK,   # the firmware's own clock
    "stats": WINDOW_MODE_STATS,   # the firmware's CPU/RAM/GPU gauges
    "icon": WINDOW_MODE_IMAGE,    # image mode fed the icon of the action on the key
    "off": WINDOW_MODE_IMAGE,     # image mode fed a black icon
}
WIDE_DEFAULT = "clock"

# A placed "Wide screen" action carries settings of its own; a mode (or fit)
# set there overrides the global one for as long as that instance is on
# screen, so each layout can have its own -- the gauges on one profile, a
# plugin's image on another.
WIDE_ACTION = "com.ulanzi.d200x.widescreen"

# How an image lands on the 458x196 screen in "icon" mode. "letterbox" fits
# it, keeping its shape (a square icon gets black bars either side); "stretch"
# hands the square to the firmware as it is, which draws it across the whole
# screen -- for a plugin that composes a picture at 458:196 and squeezes it
# into the 144x144 square OpenDeck sends, the only way a wide image gets
# through OpenDeck at all.
WIDE_FIT_SETTING = "wideFit"
WIDE_FITS = ("letterbox", "stretch")
WIDE_FIT_DEFAULT = "letterbox"

# OpenDeck's own default (store/mod.rs): what the heartbeat restates until
# OpenDeck's configured value has been read -- see opendeck_brightness().
DEFAULT_BRIGHTNESS = 50

# --------------------------------------------------------------------------- #
# OpenDeck device description
# --------------------------------------------------------------------------- #

DEVICE_ID = "ulanzi-d200x"  # first two chars must match DeviceNamespace ("ul")
DEVICE_NAME = "Ulanzi D200X"
DEVICE_TYPE = 0  # plain key grid (type 7 would enable Stream Deck+ LCD strips)

ROWS = 3
COLUMNS = 5
ENCODERS = 3
TOUCHPOINTS = 2
# A virtual slot. OpenDeck draws an "infobar" between the two touchpoints (the
# Stream Deck Neo's strip) for any device that declares one. The D200X has
# none -- no display, no press -- but the slot is a home for the Wide screen
# action that costs no key and exists on every layout; the plugin paints the
# mode that instance selects on it, so the strip reads as the setting it is.
INFOBARS = 1
INFOBAR_SIZE = (248, 58)  # the canvas OpenDeck renders an infobar on

KEY_COUNT = ROWS * COLUMNS          # 15 grid slots
WIDE_KEY = 13                       # the double-width screen
PHANTOM_KEY = 14                    # right half of WIDE_KEY, not addressable
SCREEN_KEYS = [i for i in range(KEY_COUNT) if i != PHANTOM_KEY]  # 0..13
TOUCHPOINT_KEYS = [KEY_COUNT + i for i in range(TOUCHPOINTS)]    # 15, 16
DIAL_BASE = 17                      # hardware index of encoder 0

# --------------------------------------------------------------------------- #
# Timing
# --------------------------------------------------------------------------- #

# One bundle per burst of setImage events: the flush comes once no image has
# arrived for FLUSH_QUIET, or FLUSH_MAX after the first one, whichever is sooner.
# OpenDeck delivers a layout switch over up to ~0.3 s and one tick of a
# scrolling row as ~10 images over ~0.1 s. A debounce that restarts on every
# image held a dial spun fast back until it stopped; a window that closes too
# early splits a layout switch into bundles close behind each other, which
# loses cells (see BUNDLE_MIN_GAP).
FLUSH_QUIET = 0.1
FLUSH_MAX = 0.4
# Never push a bundle hard on the heels of the previous one: bundles 0.04-0.23 s
# apart lost cells, keys that then stayed black until their picture changed.
# A bundle waits until the previous one has gone over the wire -- the write
# blocks while the device is not taking data, often 0.5-1 s, which is what
# paces a scrolling row of covers -- and then BUNDLE_MIN_GAP more. There is no
# fixed decode time to wait out instead: after a 2.2 s gap writes still
# blocked, and everything reacted slowly; the size-scaled wait used before
# (0.4-1.5 s at 100 KiB/s) made a scrolling row lag and stutter.
BUNDLE_MIN_GAP = 0.5
# The firmware loses cells of a bundle it was decoding when it resets its
# USB interface (HidWorker sees that as a silent handle reacquire), and now
# that bundles name only changed cells a lost cell would stay wrong for good.
# So shortly after a reacquire every square cell is repainted once. The wide
# cell is left out: repainting it blinks whatever the firmware draws there
# (see build_bundle). No such repaint follows an ordinary layout switch any
# more: it cost a second of decode three seconds after every switch, right
# when the next press tends to come, and only a reset has been seen to lose
# cells (4 reacquires against 168 verify bundles in one log).
VERIFY_REPAINT_DELAY = 3.0
# Icons go into the bundle as 256-colour palette PNGs (dithered): a third of
# the bytes of an RGB PNG for anything photo-like, and the device receives and
# decodes them that much faster. Set to False for RGB.
ICON_PALETTE = True
# A photographic key -- cover art -- goes in as a JPEG instead: a third to a
# half of the bytes of its palette PNG (a page of covers ~180 KiB instead of ~320), and it
# looks better. Keys of text, symbols and bars have far fewer distinct colours
# (under 4000 at 196x196 across two plugins' keys, covers over 11000) and would
# smear, so only an image with JPEG_MIN_COLOURS or more qualifies. The wide
# cell always stays PNG. Set to False for PNG everywhere.
JPEG_ICONS = True
JPEG_MIN_COLOURS = 8000
JPEG_QUALITY = 80
HEARTBEAT_INTERVAL = 2.0  # keep the firmware's host watchdog fed; also the gauge refresh rate
GPU_INTERVAL = 5.0       # GPU utilisation is the expensive one to sample
RECONNECT_GRACE = 30.0   # tolerate this long of HID absence before deregistering
IMAGE_NUDGE_INTERVAL = 5.0  # how long to give OpenDeck for its first images before asking again
HID_POLL = 0.005

logger = logging.getLogger("d200x")


# --------------------------------------------------------------------------- #
# Raw HID protocol
# --------------------------------------------------------------------------- #

def build_packet(command: int, data: bytes, length: int) -> bytes:
    """Build a 1024-byte control packet."""
    packet = bytearray(PACKET_SIZE)
    packet[0:2] = HEADER
    packet[2:4] = struct.pack(">H", command)
    packet[4:8] = struct.pack("<I", length)
    packet[8:8 + len(data)] = data
    return bytes(packet)


def send_command(dev, command: int, payload: bytes) -> None:
    dev.write(build_packet(command, payload, len(payload)))


def send_bundle(dev, data: bytes) -> None:
    """Send a ZIP bundle: one header packet followed by raw 1024-byte chunks."""
    first = data[:CHUNK_DATA].ljust(CHUNK_DATA, b"\x00")
    dev.write(build_packet(CMD_SET_BUTTONS, first, len(data)))
    for offset in range(CHUNK_DATA, len(data), PACKET_SIZE):
        dev.write(data[offset:offset + PACKET_SIZE].ljust(PACKET_SIZE, b"\x00"))


def parse_input(data: bytes) -> Optional[Tuple[int, bool, Optional[int]]]:
    """Decode an input report.

    Returns ``(index, pressed, dial_event)`` where ``dial_event`` is None for
    normal keys and 0=release, 1=press, 2=turn left, 3=turn right for dials.
    """
    if len(data) < 12 or data[0:2] != HEADER:
        return None
    command = struct.unpack(">H", data[2:4])[0]
    if command not in (CMD_IN_BUTTON, CMD_IN_BUTTON_ALT):
        return None

    body = data[8:12]
    index = body[1]
    if index in (17, 18, 19) or body[2] == 2:
        return index, body[3] == 1, body[3]
    return index, body[3] == 0x01, None


# --------------------------------------------------------------------------- #
# Image handling
# --------------------------------------------------------------------------- #

def _decode_data_url(image: str) -> Optional[bytes]:
    if not image:
        return None
    if "," in image and image.startswith("data:"):
        image = image.split(",", 1)[1]
    try:
        return b64decode(image)
    except Exception:
        return None


def render_icon(raw: bytes, wide: bool, fit: str = WIDE_FIT_DEFAULT) -> bytes:
    """Convert an OpenDeck-rendered image into a D200X icon PNG.

    Stock OpenDeck renders every key at 144x144, so a square key is upscaled
    to 196x196 here. An OpenDeck that honours the key sizes declared at
    registration sends 196x196 for the keys and 458x196 for the wide screen,
    and nothing is resampled but the wide squeeze.

    The wide screen is driven by a 196x196 icon that the firmware stretches
    across its 458x196. In "letterbox" fit the image is placed on a 458x196
    canvas keeping its shape (a square icon lands centred, black bars either
    side) and the canvas is squeezed back down; in "stretch" fit the image is
    squeezed as it is, for a picture composed at 458:196 and packed into a
    square upstream.
    """
    with Image.open(io.BytesIO(raw)) as src:
        img = src.convert("RGB")
        if wide and fit != "stretch" and img.size != (WIDE_ICON_WIDTH, ICON_SIZE):
            scale = min(WIDE_ICON_WIDTH / img.width, ICON_SIZE / img.height)
            size = (max(1, round(img.width * scale)), max(1, round(img.height * scale)))
            canvas = Image.new("RGB", (WIDE_ICON_WIDTH, ICON_SIZE), (0, 0, 0))
            canvas.paste(img.resize(size, Image.Resampling.LANCZOS),
                         ((WIDE_ICON_WIDTH - size[0]) // 2, (ICON_SIZE - size[1]) // 2))
            img = canvas
        target = (WIDE_ICON_WIDTH, ICON_SIZE) if wide and WIDE_NATIVE_ICON else (ICON_SIZE, ICON_SIZE)
        if img.size != target:
            img = img.resize(target, Image.Resampling.LANCZOS)
        if JPEG_ICONS and not wide and len(img.getcolors(maxcolors=img.width * img.height)) >= JPEG_MIN_COLOURS:
            out = io.BytesIO()
            img.save(out, format="JPEG", quality=JPEG_QUALITY, optimize=True)
            return out.getvalue()
        if ICON_PALETTE:
            img = img.quantize(256, dither=Image.Dither.FLOYDSTEINBERG)
        out = io.BytesIO()
        img.save(out, format="PNG", optimize=True)
        return out.getvalue()


# What the strip on the infobar slot says, in OpenDeck's language.
STRIP_STRINGS = {
    "en": {"title": "WIDE SCREEN", "own": "THIS LAYOUT", "global": "ALL LAYOUTS",
           "clock": "Clock", "stats": "System monitor", "icon": "Action icon", "off": "Off",
           "letterbox": "letterbox", "stretch": "stretch"},
    "es": {"title": "PANTALLA ANCHA", "own": "ESTE DISEÑO", "global": "TODOS LOS DISEÑOS",
           "clock": "Reloj", "stats": "Monitor del sistema", "icon": "Icono de la acción", "off": "Apagada",
           "letterbox": "con bandas", "stretch": "estirado"},
}
STRIP_FONTS = ("/usr/share/fonts/truetype/DejaVuSans{}.ttf", "/usr/share/fonts/TTF/DejaVuSans{}.ttf",
               "/usr/share/fonts/truetype/Roboto-{}.ttf")


def _strip_font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    for pattern in STRIP_FONTS:
        suffix = ("-Bold" if bold else "") if "DejaVu" in pattern else ("Bold" if bold else "Regular")
        try:
            return ImageFont.truetype(pattern.format(suffix), size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def render_infobar_strip(mode: str, fit: str, own: bool, language: str) -> str:
    """The picture for a Wide screen instance on the infobar slot, as a data URL.

    The slot has no display, so this is only ever seen in OpenDeck's device
    view: a label naming the mode the instance selects, and whether that is
    its own (this layout) or the global value it shows through.
    """
    s = STRIP_STRINGS.get(language, STRIP_STRINGS["en"])
    main = s[mode] + (f" · {s[fit]}" if mode == "icon" else "")
    img = Image.new("RGB", INFOBAR_SIZE, (38, 38, 38))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((0, 0, INFOBAR_SIZE[0] - 1, INFOBAR_SIZE[1] - 1), radius=8, outline=(64, 64, 64))
    draw.text((12, 9), f"{s['title']} · {s['own'] if own else s['global']}", font=_strip_font(11), fill=(163, 163, 163))
    draw.text((12, 26), main, font=_strip_font(19, bold=True), fill=(229, 229, 229))
    out = io.BytesIO()
    img.save(out, format="PNG", optimize=True)
    return "data:image/png;base64," + b64encode(out.getvalue()).decode("ascii")


def _is_infobar(context: str) -> bool:
    parts = context.split(".")
    return len(parts) >= 3 and parts[2] == "Infobar"


def _wide_mode_of(settings: dict) -> Optional[str]:
    mode = str(settings.get(WIDE_SETTING) or "").lower()
    return mode if mode in WIDE_MODES else None


def _wide_fit_of(settings: dict) -> Optional[str]:
    fit = str(settings.get(WIDE_FIT_SETTING) or "").lower()
    return fit if fit in WIDE_FITS else None


def blank_icon() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (ICON_SIZE, ICON_SIZE), (0, 0, 0)).save(out, format="PNG", optimize=True)
    return out.getvalue()


def packet_starts(offset: int, length: int) -> range:
    """Absolute positions in [offset, offset + length) that begin a packet after the first.

    send_bundle puts bytes 0..CHUNK_DATA-1 behind the header and every
    following PACKET_SIZE bytes in a packet of their own, so those packets
    start at CHUNK_DATA, CHUNK_DATA + PACKET_SIZE, ...
    """
    if length <= 0:
        return range(0)
    first = CHUNK_DATA + max(0, -((CHUNK_DATA - offset) // PACKET_SIZE)) * PACKET_SIZE
    return range(first, offset + length, PACKET_SIZE)


def bundle_layout_clean(data: bytes, offset: int = 0) -> bool:
    """Whether no byte of ``data``, placed at ``offset`` in a bundle, starts a packet with a value the firmware trips on."""
    return all(data[p - offset] not in BUNDLE_BAD_BYTES for p in packet_starts(offset, len(data)))


_DOS_TIME, _DOS_DATE = 0, 0x21   # 1980-01-01 00:00, what zipfile writes for an undated entry


def _zip_entry(name: str, data: bytes) -> Tuple[bytes, tuple]:
    """Local file header + name + deflated data, and what the central directory will need."""
    packer = zlib.compressobj(6, zlib.DEFLATED, -15)
    packed = packer.compress(data) + packer.flush()
    crc = zlib.crc32(data) & 0xFFFFFFFF
    raw_name = name.encode("ascii")
    local = struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 0, 8, _DOS_TIME, _DOS_DATE,
                        crc, len(packed), len(data), len(raw_name), 0) + raw_name + packed
    return local, (raw_name, crc, len(packed), len(data))


def _zip_central(meta: tuple, offset: int) -> bytes:
    raw_name, crc, csize, usize = meta
    return struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 0x0314, 20, 0, 8, _DOS_TIME, _DOS_DATE,
                       crc, csize, usize, len(raw_name), 0, 0, 0, 0, 0o600 << 16, offset) + raw_name


def _zip_pad(index: int, length: int) -> Tuple[bytes, tuple]:
    """An unreferenced entry whose only job is to shift what follows it; its bytes are incompressible so the shift grows with ``length``."""
    return _zip_entry(f"pad/{index}", random.Random(length).randbytes(length))


def is_jpeg(icon: bytes) -> bool:
    return icon[:2] == b"\xff\xd8"


def build_bundle(icons: Dict[int, bytes], omit: Optional[frozenset] = None) -> bytes:
    """Pack icons + manifest into the ZIP bundle the firmware expects.

    Cells listed in ``omit`` get no manifest entry at all. A cell that is named
    in the manifest is repainted when the bundle lands, so the wide screen is
    left out whenever the firmware is the one drawing it -- otherwise every
    push flashes the icon underneath for as long as the repaint takes.

    The firmware chokes on a 0x00/0x7c byte at the start of a packet, so the
    ZIP is written by hand: every entry is deflated once and, where its bytes
    would land such a value on a packet start, slid along with a small padding
    entry in front of it until they do not. The central directory at the end
    gets the same treatment. A few checks per entry, instead of re-deflating
    the whole bundle and hoping.
    """
    omit = omit or frozenset()
    manifest: Dict[str, dict] = {}
    files: List[Tuple[str, bytes]] = [("dummy.txt", b"init")]
    written: Dict[str, bool] = {}
    for index in SCREEN_KEYS:
        if index in omit:
            continue
        entry = {"State": 0, "ViewParam": [{"Text": ""}]}
        png = icons.get(index)
        if png:
            # Content-addressed so identical icons are stored once. Every icon
            # a manifest names has to travel in the same bundle: the firmware
            # keeps no files between bundles, and naming one sent earlier
            # paints the cell black.
            name = f"icons/{hashlib.sha1(png).hexdigest()[:12]}.{'jpg' if is_jpeg(png) else 'png'}"
            if name not in written:
                files.append((name, png))
                written[name] = True
            entry["ViewParam"][0]["Icon"] = name
        manifest[f"{index % COLUMNS}_{index // COLUMNS}"] = entry
    files.append(("manifest.json", json.dumps(manifest, sort_keys=True, separators=(",", ":"), indent=2).encode("ascii")))

    entries = [_zip_entry(name, data) for name, data in files]
    layout = _layout_bundle(entries)
    if layout is None:
        logger.warning("No clean bundle layout found; sending one with a bad packet start anyway")
        layout = _layout_bundle(entries, force=True)
    return layout


def _layout_bundle(entries: List[Tuple[bytes, tuple]], force: bool = False) -> Optional[bytes]:
    """Place the entries, padding where needed, so that no packet starts on a byte the firmware trips on.

    A padding entry's own header has fixed zero bytes, so when a packet start
    falls into it no padding length helps: the offset itself must move, i.e.
    the previous entry needs a different padding. Hence a depth-first search
    over the entries (depth = their number, ~15) with a budget on checks; the
    first entry seldom needs more than a handful. The last entry is the
    manifest, laid out together with the central directory behind it, whose
    bytes depend on every offset chosen.
    """
    last = len(entries) - 1
    pads: Dict[Tuple[int, int], Tuple[bytes, tuple]] = {}
    chosen: List[Optional[Tuple[bytes, tuple]]] = [None] * len(entries)
    budget = [20000]

    def pad_for(count: int, length: int) -> Tuple[bytes, tuple]:
        key = (count, length)
        if key not in pads:
            pads[key] = _zip_pad(count, length)
        return pads[key]

    def tail(records: List[Tuple[tuple, int]], offset: int, pad: Optional[Tuple[bytes, tuple]]) -> bytes:
        recs = list(records)
        body = b""
        if pad is not None:
            recs.append((pad[1], offset))
            body = pad[0]
        recs.append((entries[last][1], offset + len(body)))
        body += entries[last][0]
        central = b"".join(_zip_central(meta, at) for meta, at in recs)
        end = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, len(recs), len(recs), len(central), offset + len(body), 0)
        return body + central + end

    def place(i: int, out: bytearray, records: List[Tuple[tuple, int]], count: int) -> Optional[bytes]:
        local, meta = entries[i]
        options = [None] + list(range(1, BUNDLE_MAX_PAD + 1))
        for length in options:
            if budget[0] <= 0 and not force:
                return None
            budget[0] -= 1
            pad = None if length is None else pad_for(count, length)
            offset = len(out)
            if i == last:
                candidate = tail(records, offset, pad)
                if force or bundle_layout_clean(candidate, offset):
                    return bytes(out) + candidate
                continue
            if pad is not None and not (force or bundle_layout_clean(pad[0], offset)):
                continue
            start = offset + (0 if pad is None else len(pad[0]))
            if not (force or bundle_layout_clean(local, start)):
                continue
            grown = bytearray(out)
            recs = list(records)
            if pad is not None:
                recs.append((pad[1], offset))
                grown.extend(pad[0])
            recs.append((meta, start))
            grown.extend(local)
            result = place(i + 1, grown, recs, count + (0 if pad is None else 1))
            if result is not None:
                return result
            if force:
                return None
        return None

    return place(0, bytearray(), [], 0)


# --------------------------------------------------------------------------- #
# OpenDeck settings
# --------------------------------------------------------------------------- #

def opendeck_brightness() -> Optional[int]:
    """OpenDeck's configured brightness from its settings file; None if unknown.

    OpenDeck only sends setBrightness when the value changes or the device
    sleeps and wakes -- the configured value never arrives at registration,
    the one thing that may is a 0 when sleep-on-lock is active -- and the
    inbound event that would let a plugin report one is reserved for its own
    starter pack. So a freshly connected plugin has no other way to learn the
    value it is expected to restate.

    The file is <config>/opendeck/settings.json: two directories above the
    plugin when it was installed by copying. But OpenDeck starts a plugin with
    its directory as the working directory and the kernel hands that back
    resolved, so a --link install runs from the git checkout and cannot find
    OpenDeck's directory from its own path. Hence the candidates, each
    accepted only if its plugins/ entry for this plugin resolves to the code
    actually running -- a native and a Flatpak config may both exist. OpenDeck
    saves the file by renaming, so it is briefly absent during a save; the
    backup that leaves behind still holds the previous value.
    """
    plugin_dir = os.path.abspath(os.path.dirname(__file__))
    home = os.path.expanduser("~")
    candidates = [
        os.path.dirname(os.path.dirname(plugin_dir)),
        os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config"), "opendeck"),
        os.path.join(home, ".var", "app", "me.amankhanna.opendeck", "config", "opendeck"),
    ]
    for config_dir in candidates:
        entry = os.path.join(config_dir, "plugins", os.path.basename(plugin_dir))
        if os.path.realpath(entry) != os.path.realpath(plugin_dir):
            continue
        for name in ("settings.json", "settings.json.bak"):
            path = os.path.join(config_dir, name)
            try:
                with open(path) as handle:
                    return max(0, min(100, int(json.load(handle)["brightness"])))
            except (OSError, ValueError, TypeError, KeyError) as exc:
                logger.debug("No brightness in %s (%s)", path, exc)
    logger.warning("Could not read OpenDeck's brightness for %s; keeping the last known value",
                   plugin_dir)
    return None


# --------------------------------------------------------------------------- #
# System statistics
# --------------------------------------------------------------------------- #

class SystemStats:
    """CPU / RAM / GPU utilisation, read straight from /proc and /sys.

    The firmware has no way of measuring the host, so the three percentages it
    draws on the status screen are whatever the last SET_SMALL_WINDOW command
    carried -- send zeroes and the gauges sit at zero.
    """

    def __init__(self) -> None:
        self._cpu_prev: Optional[Tuple[int, int]] = None
        self._gpu_nodes = sorted(glob.glob("/sys/class/drm/card*/device/gpu_busy_percent"))
        self._nvidia = None if self._gpu_nodes else shutil.which("nvidia-smi")
        self._gpu_value = 0
        self._gpu_read = 0.0

    def read(self) -> Tuple[int, int, int]:
        return self._cpu(), self._memory(), self._gpu()

    def _cpu(self) -> int:
        try:
            with open("/proc/stat") as handle:
                fields = [int(value) for value in handle.readline().split()[1:]]
        except (OSError, ValueError):
            return 0
        if len(fields) < 5:
            return 0

        idle = fields[3] + fields[4]  # idle + iowait
        total = sum(fields)
        previous, self._cpu_prev = self._cpu_prev, (idle, total)
        if previous is None:
            return 0

        total_delta = total - previous[1]
        if total_delta <= 0:
            return 0
        busy = total_delta - (idle - previous[0])
        return max(0, min(100, round(100 * busy / total_delta)))

    def _memory(self) -> int:
        values: Dict[str, int] = {}
        try:
            with open("/proc/meminfo") as handle:
                for line in handle:
                    key, _, rest = line.partition(":")
                    if key in ("MemTotal", "MemAvailable"):
                        values[key] = int(rest.split()[0])
                        if len(values) == 2:
                            break
        except (OSError, ValueError):
            return 0

        total = values.get("MemTotal", 0)
        if total <= 0:
            return 0
        return max(0, min(100, round(100 * (total - values.get("MemAvailable", 0)) / total)))

    def _gpu(self) -> int:
        now = time.monotonic()
        if now - self._gpu_read < GPU_INTERVAL:
            return self._gpu_value
        self._gpu_read = now

        for node in self._gpu_nodes:  # amdgpu exposes this directly
            try:
                with open(node) as handle:
                    self._gpu_value = max(0, min(100, int(handle.read().strip())))
                return self._gpu_value
            except (OSError, ValueError):
                continue

        if self._nvidia:
            try:
                result = subprocess.run(
                    [self._nvidia, "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
                    capture_output=True, text=True, timeout=2, check=True)
                self._gpu_value = max(0, min(100, int(result.stdout.split()[0])))
            except Exception:
                # Don't keep paying for a query that does not work.
                self._nvidia = None
                self._gpu_value = 0
        return self._gpu_value


# --------------------------------------------------------------------------- #
# HID worker
# --------------------------------------------------------------------------- #

class HidWorker(threading.Thread):
    """Owns the HID handle: all reads and writes happen on this thread.

    The D200X briefly resets its USB interface while it decodes a large icon
    bundle. That looks exactly like an unplug, so the worker silently reopens
    the handle and only reports a disconnect once the device has been missing
    for ``RECONNECT_GRACE`` seconds.
    """

    def __init__(self, loop: asyncio.AbstractEventLoop, on_connect, on_disconnect, on_reacquire, on_input):
        super().__init__(name="d200x-hid", daemon=True)
        self._loop = loop
        self._on_connect = on_connect
        self._on_disconnect = on_disconnect
        self._on_reacquire = on_reacquire
        self._on_input = on_input
        self.bundle_written = 0.0  # when the last bundle finished going over the wire; written here, read on the loop
        self._commands: "queue.Queue[Tuple[str, tuple]]" = queue.Queue()
        self._retry: Optional[Tuple[str, tuple]] = None  # a write that failed; goes out first
        self._stop = threading.Event()
        self._dev = None
        self._announced = False
        self._missing_since: Optional[float] = None

    # -- public API (thread safe) ------------------------------------------- #

    def submit(self, kind: str, *args) -> None:
        self._commands.put((kind, args))

    def stop(self) -> None:
        self._stop.set()

    @property
    def connected(self) -> bool:
        """Whether a handle is open right now. A plain read, safe from any thread."""
        return self._dev is not None

    # -- internals ---------------------------------------------------------- #

    def _dispatch(self, callback, *args) -> None:
        self._loop.call_soon_threadsafe(callback, *args)

    def _open(self) -> bool:
        try:
            devices = hid.enumerate(VENDOR_ID, PRODUCT_ID)
            if not devices:
                return False
            dev = hid.device()
            dev.open_path(devices[0]["path"])
            dev.set_nonblocking(True)
        except Exception as exc:
            logger.debug("Open failed: %s", exc)
            return False

        self._dev = dev
        self._missing_since = None
        if not self._announced:
            self._announced = True
            logger.info("D200X connected")
            self._dispatch(self._on_connect)
        else:
            logger.info("D200X HID handle reacquired")
            # A reset may have cost the firmware cells of the bundle it was
            # decoding; a pending retry resends that bundle, the verify
            # repaint covers the cells it did not name.
            self._dispatch(self._on_reacquire)
        return True

    def _drop(self, reason: str) -> None:
        if self._dev is not None:
            try:
                self._dev.close()
            except Exception:
                pass
            self._dev = None
        if self._missing_since is None:
            self._missing_since = time.monotonic()
            logger.debug("HID handle lost (%s)", reason)

    def _check_gone(self) -> None:
        if (self._announced and self._missing_since is not None
                and time.monotonic() - self._missing_since > RECONNECT_GRACE):
            self._announced = False
            self._missing_since = None
            logger.warning("D200X gone for %.0fs — reporting disconnect", RECONNECT_GRACE)
            self._dispatch(self._on_disconnect)

    def _run_commands(self) -> None:
        while True:
            if self._retry is not None:
                kind, args = self._retry
                self._retry = None
            else:
                try:
                    kind, args = self._commands.get_nowait()
                except queue.Empty:
                    return
            try:
                if kind == "bundle":
                    started = time.monotonic()
                    send_bundle(self._dev, args[0])
                    self.bundle_written = time.monotonic()
                    if self.bundle_written - started > 0.1:
                        logger.info("Bundle write blocked %.2fs (%.1f KiB)",
                                    self.bundle_written - started, len(args[0]) / 1024)
                elif kind == "command":
                    send_command(self._dev, args[0], args[1])
            except Exception as exc:
                # Keep the failed write at the head of the line so it survives
                # the reconnect in its place: what was queued behind it -- the
                # mode restated behind a bundle -- was meant to land after it.
                self._retry = (kind, args)
                self._drop(f"write: {exc}")
                return

    def run(self) -> None:
        while not self._stop.is_set():
            if self._dev is None:
                if not self._open():
                    self._check_gone()
                    time.sleep(1.0)
                continue

            self._run_commands()
            if self._dev is None:
                continue

            try:
                report = self._dev.read(PACKET_SIZE)
            except Exception as exc:
                self._drop(f"read: {exc}")
                continue

            if report:
                event = parse_input(bytes(report))
                if event:
                    self._dispatch(self._on_input, event)
            else:
                time.sleep(HID_POLL)

        self._drop("shutdown")


# --------------------------------------------------------------------------- #
# Plugin
# --------------------------------------------------------------------------- #

class D200XPlugin:
    def __init__(self, port: int, uuid: str, register_event: str, language: str = "en"):
        self._port = port
        self._uuid = uuid
        self._register_event = register_event
        self._language = language if language in STRIP_STRINGS else "en"
        self._ws = None
        self._loop: asyncio.AbstractEventLoop
        self._hid: Optional[HidWorker] = None

        self._icons: Dict[int, bytes] = {}
        self._blank = b""
        self._sent_signature: Optional[str] = None
        self._flush_handle: Optional[asyncio.TimerHandle] = None
        self._burst_started = 0.0  # loop time of the first flush request since the last flush
        self._flush_task: Optional[asyncio.Task] = None
        self._nudge_task: Optional[asyncio.Task] = None
        self._images_seen = False          # has OpenDeck sent any setImage since registering?
        self._last_bundle = 0.0
        self._registered = False
        self._window_mode = WINDOW_MODE_CLOCK
        self._global_wide = WIDE_DEFAULT       # from the plugin's global settings
        self._global_fit = WIDE_FIT_DEFAULT
        self._instances: Dict[str, dict] = {}  # visible "Wide screen" instances: context -> their settings
        self._wide_applied: Optional[Tuple[str, str]] = None  # (mode, fit) last acted upon
        self._wide_raw: Optional[bytes] = None  # OpenDeck's last image for the wide key, before fitting
        self._burst: List[float] = []            # arrival times of the images behind the next bundle
        self._settings_seen = False
        self._painted: Dict[int, bytes] = {}  # what the bundles so far put on each cell; missing = unknown
        self._image_sizes: Dict[bool, Tuple[int, int]] = {}  # size OpenDeck renders a key (False) / the wide key (True) at
        self._verify_handle: Optional[asyncio.TimerHandle] = None
        self._verify_pass = False  # the next flush is the verify repaint and must not arm another
        self._brightness = DEFAULT_BRIGHTNESS  # until OpenDeck's own value is read, at connect
        self._stats = SystemStats()
        self._stats_cache: Tuple[int, int, int] = (0, 0, 0)

    # -- websocket ---------------------------------------------------------- #

    async def _send(self, payload: dict) -> None:
        if self._ws is None:
            logger.warning("Dropped %s: no websocket", payload.get("event"))
            return
        try:
            await self._ws.send(json.dumps(payload))
        except Exception as exc:
            logger.warning("Failed to send %s: %s", payload.get("event"), exc)

    async def run(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._blank = await asyncio.to_thread(blank_icon)

        self._hid = HidWorker(
            self._loop,
            lambda: self._loop.create_task(self._on_device_connected()),
            lambda: self._loop.create_task(self._on_device_disconnected()),
            self._arm_verify_repaint,  # after a reacquire: the reset may have lost cells of the bundle in flight
            self._on_hid_input,
        )

        heartbeat: Optional[asyncio.Task] = None
        try:
            async with websockets.connect(f"ws://127.0.0.1:{self._port}") as ws:
                self._ws = ws
                await self._send({"event": self._register_event, "uuid": self._uuid})
                logger.info("Registered plugin %s on port %d", self._uuid, self._port)
                await self._send({"event": "getGlobalSettings", "context": self._uuid})

                # Only now may the HID worker report a connection: registerDevice
                # has nowhere to go before the socket is up.
                self._hid.start()
                heartbeat = self._loop.create_task(self._heartbeat_loop())

                async for message in ws:
                    try:
                        await self._on_message(json.loads(message))
                    except Exception:
                        logger.exception("Error handling message")
        finally:
            if heartbeat is not None:
                heartbeat.cancel()
            self._hid.stop()
        logger.info("Websocket closed, exiting")

    # -- device lifecycle --------------------------------------------------- #

    async def _send_register_device(self) -> None:
        await self._send({
            "event": "registerDevice",
            "payload": {
                "id": DEVICE_ID,
                "plugin": self._uuid,
                "name": DEVICE_NAME,
                "rows": ROWS,
                "columns": COLUMNS,
                "encoders": ENCODERS,
                "touchpoints": TOUCHPOINTS,
                "infobars": INFOBARS,
                "type": DEVICE_TYPE,
                # The real displays. Stock OpenDeck ignores these and renders
                # every key at 144x144; an OpenDeck with plugin device key
                # sizes (josbol/OpenDeck, feat/plugin-device-key-size) renders
                # the keys at 196x196 and the wide screen as one 458x196 key
                # covering two columns -- slot 14 then vanishes from its view.
                "key_size": {"width": ICON_SIZE, "height": ICON_SIZE},
                "key_sizes": {str(WIDE_KEY): {"width": WIDE_ICON_WIDTH, "height": ICON_SIZE, "span": 2}},
            },
        })

    async def _on_device_connected(self) -> None:
        await self._send_register_device()
        self._registered = True
        # Read now rather than remembered: OpenDeck only sends setBrightness to
        # registered devices, so a slider moved while this one was unplugged
        # never reached us. Its settings file did see it. A failed read keeps
        # the last known value rather than pushing a default onto the device.
        brightness = opendeck_brightness()
        if brightness is not None:
            self._brightness = brightness
        logger.info("Registered device %s with OpenDeck; heartbeat every %.0fs "
                    "(brightness %d outside stats mode)",
                    DEVICE_ID, HEARTBEAT_INTERVAL, self._brightness)

        # A device that has just been powered up is showing its boot logo, and
        # one that was merely replugged is showing whatever it had before. Either
        # way we no longer know what is on the wide cell -- or on any cell: the
        # last bundle sent is no longer what the device shows, so an identical
        # one must not be deduplicated away. The next bundle paints everything.
        self._painted.clear()
        self._sent_signature = None

        # OpenDeck bakes titles into the images it renders, so the firmware must
        # not draw labels of its own on top.
        self._hid.submit("command", CMD_SET_LABEL_STYLE, json.dumps({
            "Align": "bottom",
            "Color": 0xFFFFFF,
            "FontName": "Roboto",
            "ShowTitle": False,
            "Size": 10,
            "Weight": 80,
        }).encode("utf-8"))
        if brightness is not None:
            # OpenDeck sets its brightness on every Elgato deck it connects but
            # never tells a plugin device, so do it here: every mode then
            # starts from OpenDeck's value, not only the ones whose heartbeat
            # restates it.
            self._push_brightness()
        self._push_window_mode("device connected")

        if self._icons:
            # Re-arm the cached bundle rather than asking OpenDeck to re-render:
            # a rerender request on every firmware reset turns into a loop.
            logger.info("Restoring %d cached icons", len(self._icons))
            self._schedule_flush()
        else:
            self._images_seen = False
            await self._send({"event": "rerenderImages", "payload": DEVICE_ID})
            if self._nudge_task is not None:
                self._nudge_task.cancel()
            self._nudge_task = self._loop.create_task(self._nudge_images())

    async def _on_device_disconnected(self) -> None:
        if not self._registered:
            return
        self._registered = False
        await self._send({"event": "deregisterDevice", "payload": DEVICE_ID})
        logger.info("Deregistered device %s", DEVICE_ID)

    async def _nudge_images(self) -> None:
        """Ask again when OpenDeck sends no images after registration.

        OpenDeck renders key images in its webview, and both the device list
        and rerenderImages reach that webview as window events. A device that
        registers while the webview is still coming up -- every login, with
        autolaunch -- can miss either, and nothing ever prompts a second
        attempt: the keys stay black. Three bounded nudges, the middle one a
        re-registration, which makes OpenDeck announce the device again --
        needed because rerenderImages only redraws whichever device the
        OpenDeck window has selected, and the announcement is what makes it
        select a device it never saw. The re-registration does replay every
        action's willDisappear/willAppear, as a replug would, and on a
        multi-device set-up may leave the window on another device; that is
        the price of ten seconds of black keys, paid only then. Unlike a
        rerender on every firmware reset this cannot loop: it stops the moment
        OpenDeck sends any image -- an empty key's null included, since a
        profile with nothing on it is not a webview that missed us.
        """
        for step in ("rerender", "reregister", "rerender", None):
            await asyncio.sleep(IMAGE_NUDGE_INTERVAL)
            if self._images_seen or not self._registered:
                return
            if step is None:
                logger.warning("Still no images from OpenDeck; waiting for it to send some")
            elif step == "reregister":
                logger.warning("No images from OpenDeck yet; re-registering the device")
                await self._send({"event": "deregisterDevice", "payload": DEVICE_ID})
                await self._send_register_device()
            else:
                logger.warning("No images from OpenDeck yet; asking again")
                await self._send({"event": "rerenderImages", "payload": DEVICE_ID})

    # -- inbound events ----------------------------------------------------- #

    async def _on_message(self, message: dict) -> None:
        event = message.get("event")
        if event == "setImage":
            self._on_set_image(message)
        elif event == "setBrightness":
            self._push_brightness(message.get("brightness", DEFAULT_BRIGHTNESS))
            logger.debug("Brightness -> %d", self._brightness)
        elif event == "didReceiveGlobalSettings":
            self._on_global_settings((message.get("payload") or {}).get("settings") or {})
        elif event in ("willAppear", "didReceiveSettings"):
            if message.get("action") == WIDE_ACTION and message.get("context"):
                self._on_instance(message["context"], (message.get("payload") or {}).get("settings") or {}, event)
        elif event == "willDisappear":
            if message.get("action") == WIDE_ACTION and message.get("context"):
                self._on_instance_gone(message["context"])
        elif event in ("deviceDidConnect", "deviceDidDisconnect"):
            pass
        else:
            logger.debug("Ignoring event %s", event)

    def _on_global_settings(self, settings: dict) -> None:
        mode = _wide_mode_of(settings) or WIDE_DEFAULT
        fit = _wide_fit_of(settings) or WIDE_FIT_DEFAULT
        if (mode, fit) == (self._global_wide, self._global_fit) and self._settings_seen:
            return
        self._settings_seen = True
        self._global_wide, self._global_fit = mode, fit
        self._wide_changed("global settings")
        # Strips showing the global value through must follow it.
        for context in list(self._instances):
            if _is_infobar(context):
                self._paint_infobar(context)

    # -- per-layout overrides ----------------------------------------------- #
    #
    # OpenDeck sends the plugin's own action events over this same socket, so
    # every visible "Wide screen" instance is known together with its
    # settings. One that names a mode (or fit) of its own overrides the global
    # value while it is on screen -- the last to appear wins -- and a profile
    # switch replays willDisappear / willAppear, so the override follows the
    # layout: the gauges on one profile, a plugin's picture on another.

    def _on_instance(self, context: str, settings: dict, event: str) -> None:
        self._instances.pop(context, None)
        self._instances[context] = settings
        self._wide_changed(f"{event} {context}")
        if _is_infobar(context):
            self._paint_infobar(context)

    def _paint_infobar(self, context: str) -> None:
        """Draw what a Wide screen instance on the infobar slot selects, as its icon."""
        settings = self._instances.get(context) or {}
        mode, fit = _wide_mode_of(settings), _wide_fit_of(settings)
        own = mode is not None or fit is not None
        image = render_infobar_strip(mode or self._global_wide, fit or self._global_fit, own, self._language)
        self._loop.create_task(self._send({"event": "setImage", "context": context, "payload": {"image": image, "target": 0}}))

    def _on_instance_gone(self, context: str) -> None:
        if self._instances.pop(context, None) is not None:
            self._wide_changed(f"willDisappear {context}")

    @property
    def _wide_setting(self) -> str:
        """The effective mode: a visible instance's own, else the global one."""
        for settings in reversed(list(self._instances.values())):
            mode = _wide_mode_of(settings)
            if mode:
                return mode
        return self._global_wide

    @property
    def _wide_fit(self) -> str:
        for settings in reversed(list(self._instances.values())):
            fit = _wide_fit_of(settings)
            if fit:
                return fit
        return self._global_fit

    def _wide_changed(self, note: str) -> None:
        mode, fit = self._wide_setting, self._wide_fit
        if (mode, fit) == self._wide_applied:
            return
        self._wide_applied = (mode, fit)
        logger.info("Wide screen: %s, %s fit (%s)", mode, fit, note)
        if self._wide_raw is not None:
            try:
                self._icons[WIDE_KEY] = render_icon(self._wide_raw, wide=True, fit=fit)
            except Exception as exc:
                logger.warning("Could not re-fit the wide image: %s", exc)
        self._apply_wide_mode()

    def _note_image_size(self, raw: bytes, wide: bool, position: int = -1) -> None:
        # Says which OpenDeck this is: stock renders 144x144 for every key, one
        # that honours the declared key sizes 196x196 and 458x196 for the wide.
        with Image.open(io.BytesIO(raw)) as img:
            size, fmt = img.size, img.format
        if self._image_sizes.get(wide) != size:
            self._image_sizes[wide] = size
            logger.info("OpenDeck renders the %s at %dx%d (key %d, %s)", "wide key" if wide else "keys", *size, position, fmt)

    def _on_set_image(self, message: dict) -> None:
        if message.get("device") not in (None, DEVICE_ID):
            return
        self._images_seen = True

        controller = message.get("controller")
        position = message.get("position")

        if controller is None and position is None:
            self._icons.clear()
            self._wide_raw = None
            self._schedule_flush()
            return

        # The dials have no displays of their own.
        if controller != "Keypad" or not isinstance(position, int):
            return
        if position == PHANTOM_KEY or position not in SCREEN_KEYS:
            # 14 is the right half of the wide screen; 15/16 are the side
            # buttons, which have no display.
            return

        raw = _decode_data_url(message.get("image") or "")
        if raw is None:
            self._icons.pop(position, None)
            if position == WIDE_KEY:
                self._wide_raw = None
            self._schedule_flush()
            return

        if position == WIDE_KEY:
            self._wide_raw = raw
        self._burst.append(time.monotonic())
        try:
            self._note_image_size(raw, wide=(position == WIDE_KEY), position=position)
            icon = render_icon(raw, wide=(position == WIDE_KEY), fit=self._wide_fit)
        except Exception as exc:
            logger.warning("Could not decode image for key %s: %s", position, exc)
            return

        self._icons[position] = icon
        self._schedule_flush()

    # -- outbound HID input ------------------------------------------------- #

    def _on_hid_input(self, event: Tuple[int, bool, Optional[int]]) -> None:
        index, pressed, dial = event

        if dial is not None:
            if not (DIAL_BASE <= index < DIAL_BASE + ENCODERS):
                return
            position = index - DIAL_BASE
            if dial == 1:
                payload = {"event": "encoderDown", "payload": {"device": DEVICE_ID, "position": position}}
            elif dial == 0:
                payload = {"event": "encoderUp", "payload": {"device": DEVICE_ID, "position": position}}
            elif dial in (2, 3):
                payload = {"event": "encoderChange", "payload": {
                    "device": DEVICE_ID, "position": position, "ticks": -1 if dial == 2 else 1}}
            else:
                return
            # The firmware turns the backlight up to full whenever a dial moves
            # and leaves it there until the next brightness command -- the
            # heartbeat, up to HEARTBEAT_INTERVAL later. Answering every dial
            # event with the brightness shortens that to a flash; only an
            # OpenDeck brightness of 100 leaves nothing to see.
            if self._hid is not None:
                self._push_brightness()
        elif index in SCREEN_KEYS or index in TOUCHPOINT_KEYS:
            payload = {"event": "keyDown" if pressed else "keyUp",
                       "payload": {"device": DEVICE_ID, "position": index}}
        else:
            logger.debug("Unmapped hardware index %d", index)
            return

        self._loop.create_task(self._send(payload))

    # -- icon bundle flushing ----------------------------------------------- #

    def _schedule_flush(self) -> None:
        now = self._loop.time()
        if self._flush_handle is None:
            self._burst_started = now
        else:
            self._flush_handle.cancel()
        self._flush_handle = self._loop.call_at(min(now + FLUSH_QUIET, self._burst_started + FLUSH_MAX),
                                                self._start_flush)

    def _start_flush(self) -> None:
        self._flush_handle = None
        if self._flush_task is None or self._flush_task.done():
            self._flush_task = self._loop.create_task(self._flush())
        else:
            # A bundle is already on its way out; queue another pass after it.
            self._schedule_flush()

    def _arm_verify_repaint(self) -> None:
        if self._verify_handle is not None:
            self._verify_handle.cancel()
        self._verify_handle = self._loop.call_later(VERIFY_REPAINT_DELAY, self._start_verify_repaint)

    def _start_verify_repaint(self) -> None:
        self._verify_handle = None
        self._verify_pass = True
        for index in SCREEN_KEYS:
            if index != WIDE_KEY:
                self._painted.pop(index, None)
        self._sent_signature = None
        self._schedule_flush()

    async def _flush(self) -> None:
        # The gap counts from when the previous bundle finished going over the
        # wire. A write that failed is only retried after a reacquire, so the
        # wait for it gives up after a few seconds rather than hold every flush.
        give_up = time.monotonic() + 5.0
        while self._hid and self._hid.bundle_written < self._last_bundle and time.monotonic() < give_up:
            await asyncio.sleep(0.01)
        if self._hid and self._hid.bundle_written:
            wait = BUNDLE_MIN_GAP - (time.monotonic() - self._hid.bundle_written)
            if wait > 0:
                await asyncio.sleep(wait)

        # Read after the sleep, so a verify armed while this flush waited is
        # consumed by it rather than arming a second pass.
        verify, self._verify_pass = self._verify_pass, False
        icons = {index: self._icons.get(index, self._blank) for index in SCREEN_KEYS}
        icons[WIDE_KEY] = self._wide_icon()

        # A cell is named in a bundle only when what is on it has to change:
        # every cell named is repainted when the bundle lands, a cell left out
        # is left alone, picture and mode both. Sending only the changed cells
        # keeps a bundle small -- one live key is one icon, not fourteen -- and
        # the device decodes a small bundle without the USB reset a large one
        # provokes (see HidWorker). The wide cell matters most: painting it
        # also drops the firmware back to its default small-window screen, so
        # in clock and stats mode it is blanked once -- the boot logo after a
        # power cut, or an old action's icon, would otherwise show through --
        # and then omitted while live keys elsewhere push bundle after bundle;
        # in image mode it is painted when its icon changes and omitted while
        # it does not. At connect nothing is known about any cell, so the first
        # bundle paints them all.
        omit = frozenset(i for i in SCREEN_KEYS if self._painted.get(i) == icons[i])
        if len(omit) == len(SCREEN_KEYS):
            return

        signature = hashlib.sha1(
            b"".join(hashlib.sha1(icons[i]).digest() for i in SCREEN_KEYS if i not in omit)
            + repr(sorted(omit)).encode()
        ).hexdigest()
        if signature == self._sent_signature:
            return

        bundle = await asyncio.to_thread(build_bundle, icons, omit)
        self._sent_signature = signature
        self._last_bundle = time.monotonic()
        self._hid.submit("bundle", bundle)
        burst, self._burst = self._burst, []
        timing = ""
        if burst:
            # how long OpenDeck took to deliver the images behind this bundle, and how long ago the last one came
            timing = f"; {len(burst)} images over {burst[-1] - burst[0]:.2f}s, last {self._last_bundle - burst[-1]:.2f}s ago"
        painted = [i for i in SCREEN_KEYS if i not in omit]
        jpegs = sum(1 for i in painted if is_jpeg(icons[i]))
        logger.info("Pushed icon bundle (%d of %d cells%s, %.1f KiB%s%s%s%s)", len(painted), len(SCREEN_KEYS),
                    f" {painted}" if len(painted) <= 4 else "", len(bundle) / 1024,
                    f", {jpegs} as JPEG" if jpegs else "",
                    "" if WIDE_KEY in omit else ", wide cell repainted",
                    ", verify repaint" if verify else "", timing)
        for index in SCREEN_KEYS:
            if index not in omit:
                self._painted[index] = icons[index]
        if WIDE_KEY not in omit:
            # Painting the cell drops the firmware back to its default
            # small-window screen -- the gauges, frozen at whatever the last
            # command carried -- drawn over what was just painted: in image
            # mode they would sit on top of the icon. _apply_wide_mode will not
            # restate a mode it believes is already set, so restate it here,
            # behind the bundle; the worker keeps that order even across a
            # reset.
            self._push_window_mode("wide cell repainted")

    # -- small window ------------------------------------------------------- #

    def _wide_mode(self) -> int:
        return WIDE_MODES[self._wide_setting]

    def _wide_icon(self) -> bytes:
        """What a bundle paints on the wide cell, whenever it paints it.

        Only "icon" shows the action's own image; its press reaches OpenDeck
        in every mode, only the picture is withheld. "Off" is black by
        definition, and in clock and stats mode the cell is normally omitted
        -- but the one bundle that does name it, to blank it, wants black too.
        """
        if self._wide_setting == "icon":
            return self._icons.get(WIDE_KEY, self._blank)
        return self._blank

    def _apply_wide_mode(self) -> None:
        mode = self._wide_mode()
        if mode != self._window_mode:
            self._window_mode = mode
            self._push_window_mode("setting changed")
        self._schedule_flush()

    def _push_window_mode(self, note: str = "") -> None:
        cpu, memory, gpu = self._stats_cache
        payload = f"{self._window_mode}|{cpu}|{memory}|{time.strftime('%H:%M:%S')}|{gpu}"
        self._hid.submit("command", CMD_SET_SMALL_WINDOW, payload.encode("utf-8"))
        # Worth a line whenever the mode itself is at stake: a mode command that
        # never lands leaves the wide screen on a display nobody asked for, and
        # without this the log says nothing about it. The gauge refresh restates
        # the same mode every HEARTBEAT_INTERVAL and stays quiet.
        if note:
            logger.info("Small window mode %d (%s)", self._window_mode, note)

    def _push_brightness(self, value: Optional[int] = None) -> None:
        """Send the brightness, first adopting ``value`` when one is given."""
        if value is not None:
            self._brightness = max(0, min(100, int(value)))
        self._hid.submit("command", CMD_SET_BRIGHTNESS, str(self._brightness).encode("ascii"))

    async def _heartbeat_loop(self) -> None:
        """Keep the firmware convinced there is a host.

        Left alone for long enough the D200X decides OpenDeck has gone away
        and drops back to its own standalone screens. Any command resets that
        watchdog, but not every command is invisible: restating the small
        window mode makes the firmware repaint the wide screen, which blinks.
        So stats mode feeds the gauges -- which it needs anyway -- and every
        other mode restates the brightness, the one command that cannot change
        what is on screen.
        """
        while True:
            await asyncio.sleep(HEARTBEAT_INTERVAL)
            if not self._registered or not self._hid.connected:
                # Nothing to keep alive -- and heartbeats queued while the
                # handle is being reacquired would only burst out on reconnect.
                continue
            if self._window_mode == WINDOW_MODE_STATS:
                self._stats_cache = await asyncio.to_thread(self._stats.read)
                self._push_window_mode()
            else:
                self._push_brightness()


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #

def parse_args(argv: List[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("-port", type=int, required=True)
    parser.add_argument("-pluginUUID", dest="uuid", required=True)
    parser.add_argument("-registerEvent", dest="register_event", default="registerPlugin")
    parser.add_argument("-info", dest="info", default="{}")
    known, _ = parser.parse_known_args(argv)
    return known


def main() -> int:
    logging.basicConfig(
        level=logging.DEBUG if os.environ.get("D200X_DEBUG") else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        stream=sys.stderr,
    )

    missing = [name for name, module in
               (("hidapi", hid), ("Pillow", Image), ("websockets", websockets)) if module is None]
    if missing:
        logger.error("Missing Python packages: %s", ", ".join(missing))
        logger.error("Install them on the host, e.g. "
                     "sudo pacman -S python-hidapi python-pillow python-websockets")
        return 1

    args = parse_args(sys.argv[1:])
    try:
        language = str(json.loads(args.info).get("application", {}).get("language", "en"))[:2].lower()
    except (ValueError, AttributeError):
        language = "en"
    plugin = D200XPlugin(args.port, args.uuid, args.register_event, language)
    try:
        asyncio.run(plugin.run())
    except KeyboardInterrupt:
        pass
    except Exception:
        logger.exception("Plugin terminated")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
