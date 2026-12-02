"""logic_view.py - the logic analyzer screen of funcgen_window.py.

The board records 8 digital inputs (PC0..PC7) at up to 10 million samples
per second and sends them in a "logic packet" (see scope.c). This file:
  - draws the 8 channels as stacked 0/1 traces with their names,
  - zooms (time/div, mouse wheel) and pans the picture (keys, mouse drag),
    and has two time cursors,
  - decodes UART, I2C and SPI (logic_decode.py) and writes the bytes in
    boxes under the traces, and in a data table that can be saved as CSV,
  - measures one channel: frequency, period, duty cycle, pulse widths,
  - draws a time ruler (grid lines that stay on the same moment while you
    zoom and pan) and a pop-up that measures the pulse under the mouse,
  - lets you choose which channel carries which signal (I and J keys),
  - shows or hides channels (the "Digital" boxes, keys 0-7) and can
    stretch the shown lanes to fill the screen (Fit rows, Z),
  - builds the 'L' message that tells the board the logic settings,
  - timer mode (H): records for a typed number of seconds, streamed by the
    board as "runs" (see logic.c), then shows the whole recording.

funcgen_window.py owns the window, the serial link and the trigger mode
(Auto / Normal / Single, Tab and S keys): it calls this class in logic mode.
"""

import array
import bisect
import csv
import math
import os
import statistics
import struct
import time

import pygame

import logic_decode

CHANNELS = 8
SAMPLES = 8192                     # LOGIC_SAMPLES in logic.h
# The board's logic sample rates (LOGIC_RATES in logic.c). We send the index.
RATES = [10_000, 20_000, 50_000, 100_000, 200_000, 500_000,
         1_000_000, 2_000_000, 5_000_000, 10_000_000]
# Where each input is on the Nucleo board (ch n = pin PCn).
PINS = ["A5", "A4", "CN7-35", "CN7-37", "D1", "D0", "CN10-4", "D9"]
# Trigger modes (logic.h): which edge on the trigger channel.
EDGES = ["none", "rising", "falling", "any"]
# The signals the decoders need, and the channel each one is on at the
# start: this matches the wiring table in the README (test traffic).
SIGNALS = ["UART", "SCL", "SDA", "SCK", "MOSI", "MISO", "CS"]
DEFAULT_WIRING = {"UART": 0, "SCL": 1, "SDA": 7, "SCK": 4, "MOSI": 5,
                  "MISO": 2, "CS": 3}
# The names shown on the screen, and the pin the board's test traffic
# sends each signal on (testtraffic.c).
SIGNAL_NAMES = {"UART": "UART TX", "SCL": "I2C SCL", "SDA": "I2C SDA",
                "SCK": "SPI SCK", "MOSI": "SPI MOSI", "MISO": "SPI MISO",
                "CS": "SPI CS"}
TEST_PINS = {"UART": "D8", "SCL": "D15", "SDA": "D14", "SCK": "D5",
             "MOSI": "D4", "MISO": "D10", "CS": "D6"}
UNUSED = "(unused)"
BAUDS = [9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600]
# time/div steps, 1-2-5 like an oscilloscope: 100 ns .. 10 s (the long
# ones are for timer-mode recordings)
TIME_DIVS = [round(m * 10.0 ** e, 9) for e in range(-7, 2) for m in (1, 2, 5)][:-2]
# Timer mode (H): record for a typed number of seconds, see start_recording.
MAX_RECORD_S = 60                  # LOGIC_MAX_RECORD_MS in logic.h
TIMER_MAX_RATE = 8                 # up to 5 MS/s (10 MS/s is too fast for it)
MAX_EDGES = 4_000_000              # more edges than this: stop (PC memory)
RECORD_LAST, RECORD_OVERFLOW, RECORD_STOPPED = 1, 2, 4   # flags, logic.h

WHITE, GREY, GRID, BLACK = (230, 230, 230), (140, 140, 150), (45, 50, 60), (10, 12, 16)
# one colour per channel, ch0 .. ch7 (trace line and its name)
CH_COLORS = [(0xd4, 0xd4, 0xd4), (0xc7, 0x95, 0x79), (0xff, 0x6d, 0x7f),
             (0xff, 0xb4, 0x5b), (0xe8, 0xd8, 0x36), (0x58, 0xc6, 0x67),
             (0x53, 0xa9, 0xfd), (0xaf, 0x92, 0xfb)]
CURSOR_COLOR = (230, 120, 255)
BOX_COLORS = {"UART": (255, 200, 80), "I2C": (110, 190, 255), "SPI": (255, 120, 200)}
MEASURE_COLOR = (120, 230, 230)
ARROW_COLOR = (0x55, 0x55, 0x56)   # the hover width / period arrows
LANE_LINE = (70, 76, 88)           # the solid lines between the channels
DASH_LINE = (62, 68, 80)           # the dashed time grid lines
# Inside a lane: the name on top (PAD_TOP pixels above the high level),
# the decoded boxes (BOX_H high) at the bottom, under the low level.
PAD_TOP, PAD_BOTTOM, BOX_H = 16, 18, 14
UPDATE_MS = 100                    # redraw a new capture at most 10x a second
# With the data table shown, the traces get this height (8 lanes of 45
# pixels) and the table gets the space below them.
TABLE_GRID_H = 360
ROW_H = 17                         # pixels per table row
# CSV files go into a "captures" folder next to this file.
CAPTURE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "captures")


def time_text(seconds):
    """A time for the table and the measurements, 3 digits: 1.25 us,
    26.0 us, 400 ns, 1.50 ms, ..."""
    for scale, unit in ((1.0, "s"), (1e-3, "ms"), (1e-6, "us")):
        if abs(seconds) >= scale:
            v = seconds / scale
            digits = 2 if abs(v) < 10 else 1 if abs(v) < 100 else 0
            return f"{v:.{digits}f} {unit}"
    return f"{seconds * 1e9:.0f} ns"


def ruler_text(seconds, step):
    """A label of the time ruler, e.g. "+0.2 ms", "-50 us", "0". The unit
    comes from the grid step (step 200 us -> ms), so all labels on the
    screen use the same unit and stay short."""
    for unit, name in ((1.0, "s"), (1e-3, "ms"), (1e-6, "us"), (1e-9, "ns")):
        if step / unit >= 0.1 - 1e-9:
            break
    value = seconds / unit
    decimals = 1 if step / unit < 0.999 else 0     # 0.1, 0.2, 0.5 need one
    if abs(value) < 0.5 * 10 ** -decimals:
        return "0"
    return f"{value:+.{decimals}f} {name}"


def table_rows(boxes):
    """The decoded boxes as rows for the data table and the CSV file:
    (sample, protocol, event, value in hex, info), in time order.
    The SPI MOSI and MISO bytes of the same 8 clocks become one row."""
    rows = []
    spi = {}                       # first sample of an SPI byte -> its row
    for start, end, signal, text, protocol in boxes:
        if protocol == "UART":
            if text == "?":
                rows.append([start, "UART", "byte", "?", "stop bit wrong (baud?)"])
            else:
                value = logic_decode.byte_value(text)
                rows.append([start, "UART", "byte", "%02X" % value,
                             logic_decode.ascii_text(value)])
        elif protocol == "I2C":
            if text in ("S", "P"):
                rows.append([start, "I2C", "start" if text == "S" else "stop", "", ""])
            elif text.startswith("addr"):          # "addr 42 W ACK"
                _, address, rw, ack = text.split()
                rows.append([start, "I2C", "address", address,
                             ("read" if rw == "R" else "write") + ", " + ack])
            else:                                   # "5A ACK"
                value, ack = text.split()
                rows.append([start, "I2C", "data", value, ack])
        elif signal == "CS":                       # SPI: CS went low
            rows.append([start, "SPI", "CS low", "", ""])
        elif start in spi:                         # SPI: add MISO to MOSI
            spi[start][3] += f"  {signal} {text}"
        else:
            spi[start] = [start, "SPI", "byte", f"{signal} {text}", ""]
            rows.append(spi[start])
    rows.sort(key=lambda row: row[0])
    return rows


def measure(line, rate):
    """Measurements of one channel (a logic_decode.Trace) over the whole
    recording. Returns a dict of times in seconds (None = not enough edges
    to tell). A period is from one rising edge to the next. We take the
    typical (median) value: a pause between bursts of clocks does not
    spoil it."""
    edges = line.edges
    # The edges take turns: rising, falling, rising, ... If the line starts
    # low, edge 0 is a rising one, else edge 1 is.
    up = 0 if line.first == 0 else 1
    rises = edges[up::2]
    pulses = [b - a for a, b in zip(edges, edges[1:])]   # from edge to edge
    highs, lows = pulses[up::2], pulses[1 - up::2]
    typical = lambda xs: statistics.median(xs) / rate if xs else None
    period = typical([b - a for a, b in zip(rises, rises[1:])])
    high, low = typical(highs), typical(lows)
    duty = 100 * high / period if period and high and high < period else None
    return {"period": period, "freq": 1 / period if period else None,
            "duty": duty, "high": high, "low": low, "edges": len(edges)}


def logic_command(on, rate_index, edge, trig_ch, test_on):
    """The 7 bytes of the 'L' message (see scope.c): 'L', logic mode on,
    rate index, trigger mode, trigger channel, test traffic on, check =
    the 5 bytes after 'L' added up (low 8 bits)."""
    body = bytes([on, rate_index, edge, trig_ch, test_on])
    return b"L" + body + bytes([sum(body) & 0xFF])


def record_command(ms):
    """The 6 bytes of the 'R' message (see scope.c): 'R', the recording
    time in milliseconds (4 bytes, 0 = stop), check."""
    body = struct.pack("<I", ms)
    return b"R" + body + bytes([sum(body) & 0xFF])


class LogicAnalyzer:
    def __init__(self, win, grid, nice):
        self.win = win                    # the main window (screen, fonts, link)
        self.full_grid = grid             # pygame.Rect of the drawing area
        self.nice = nice                  # number formatter: nice(1500, "Hz")
        self.rate_index = 6               # 1 MS/s
        self.tdiv_index = TIME_DIVS.index(50e-6)   # 50 us/div: I2C + SPI + some UART
        self.pan = 0.0                    # samples moved left (+) or right (-)
        self.live_tdiv = self.tdiv_index  # (time/div to go back to after timer mode)
        self.edge = 2                     # trigger on a falling edge...
        self.trig_ch = 0                  # ...of ch0 (a UART start bit)
        self.test_on = False              # the board's test traffic
        self.wiring = dict(DEFAULT_WIRING)
        self.selected = 0                 # the signal I/J change (index in SIGNALS)
        self.baud_index = BAUDS.index(115200)
        self.cursors = None               # None, or [t1, t2] in samples
        self.dragging = None              # 0 or 1 = a cursor, "pan" = the picture
        self.drag_from = (0, 0.0)         # (mouse x, pan) when the pan drag began
        self.table_on = False             # the decoded data table (V)
        self.table_top = 0                # the first row shown (scrolling)
        self.rows = []                    # its rows, see table_rows()
        self.picked = None                # sample of the row clicked last
        self.measure_ch = 0               # the measured channel (U), None = off
        self.measures = None              # see measure()
        self.message = ("", 0)            # (text, time) e.g. "Saved ..."
        self.sent_ms = -10_000            # when we last sent 'L'
        self.waiting = None               # newest capture to show (not drawn yet)
        self.shown_ms = 0
        self.view = None                  # the capture on screen (a packet dict)
        self.found_trigger = False
        self.traces = []                  # per channel: a logic_decode.Trace
        self.boxes = []                   # decoded boxes, see logic_decode.py
        self.box_starts = []              # their first samples (for bisect)
        self.box_longest = 0              # the longest box, in samples
        self.recording = None             # timer mode: see start_recording()
        self.summary = []                 # decoded text lines under the screen
        self.shown = [True] * CHANNELS    # the "Digital" tick boxes (0..7)
        self.fit = False                  # Z: shown lanes fill the trace area

    # ---- talking to the board ----
    def send(self, on):
        """Send all logic settings ('L'). on = logic mode wanted."""
        self.win.link.write(logic_command(int(on), self.rate_index, self.edge,
                                          self.trig_ch, int(self.test_on)))
        self.sent_ms = pygame.time.get_ticks()

    def check(self, packet, on):
        """If the board does not do what we want (a lost 'L', or the board
        was reset), send 'L' again, at most once a second. A logic packet
        repeats the settings, a scope packet means "logic mode is off"."""
        if pygame.time.get_ticks() - self.sent_ms < 1000:
            return
        if packet["logic"] != bool(on):
            self.send(on)
        elif on and (packet["rate_index"], packet["trig_mode"], packet["trig_ch"],
                     packet["test_on"]) != (self.rate_index, self.edge,
                                            self.trig_ch, self.test_on):
            self.send(on)

    def new_packet(self, packet):
        """A logic packet arrived. Decide (trigger mode, like the scope)
        whether it is shown. The board already looked for the trigger edge
        and tells us where it is (packet["trig"], None = not found)."""
        win = self.win
        if self.recording or (self.view and self.view.get("timer")):
            return                        # timer mode: keep its recording
        if packet["rate_index"] != self.rate_index:
            return                        # still the old rate: skip it
        if win.trigger_mode == "Single" and not win.single_armed:
            return                        # STOPPED: keep the frozen picture
        free = self.edge == 0             # trigger "none": show everything
        self.found_trigger = packet["trig"] is not None
        if self.found_trigger or free:
            self.waiting = packet
            if self.found_trigger and win.trigger_mode == "Single":
                win.single_armed = False  # caught it: freeze
                self.shown_ms = 0         # and show it at once
        elif win.trigger_mode == "Auto" or self.view is None:
            self.waiting = packet         # Auto: show it without a trigger
        # Normal / Single without a trigger: keep the old picture.

    def clear(self):
        self.view, self.waiting, self.traces, self.boxes, self.summary = None, None, [], [], []
        self.rows, self.measures, self.box_starts = [], None, []

    # ---- timer mode (H): record for a number of seconds ----
    # The board records without stopping and sends the recording, squeezed
    # into "runs" (see logic_record() in logic.c), in small record packets.
    # We turn the runs back into edges, channel by channel, and show the
    # whole recording at the end, like any capture (zoom, decode, table).
    def start_recording(self, seconds):
        seconds = min(max(seconds, 0.001), MAX_RECORD_S)
        if self.rate_index > TIMER_MAX_RATE:
            self.message = (f"Timer mode works up to {self.nice(RATES[TIMER_MAX_RATE], 'S/s')}:"
                            " lower the sample rate (PgDn)", pygame.time.get_ticks())
            return
        if not self.timer_view():          # remember the live zoom for later
            self.live_tdiv = self.tdiv_index
        self.clear()
        self.cursors = None
        self.recording = {
            "seconds": seconds, "rate": RATES[self.rate_index],
            "number": 0,                  # the packet number we expect next
            "first": None,                # the 8 inputs at the start
            "value": 0,                   # the 8 inputs at the end so far
            "pos": 0,                     # samples so far
            "edges": [array.array("q") for _ in range(CHANNELS)],
            "count": 0,                   # edges so far (all channels)
            "last_ms": pygame.time.get_ticks(),
        }
        self.win.link.write(record_command(round(seconds * 1000)))

    def stop_recording(self):
        """H while recording: the board stops and sends what it has."""
        self.win.link.write(record_command(0))

    def cancel_recording(self, why=""):
        """Give up (leaving logic mode, lost data): stop the board too."""
        if self.recording is not None:
            self.recording = None
            self.win.link.write(record_command(0))
            if why:
                self.message = (why, pygame.time.get_ticks())

    def record_packet(self, packet):
        """A record packet arrived (only while we record)."""
        r = self.recording
        if r is None:
            return                        # an old one (we gave up): ignore
        if packet["number"] != r["number"]:
            self.cancel_recording("Recording failed: data lost on the USB link")
            return
        r["number"] += 1
        r["last_ms"] = pygame.time.get_ticks()
        edges, value, pos = r["edges"], r["value"], r["pos"]
        if r["first"] is None and packet["runs"]:
            r["first"] = value = packet["runs"][0]
        # Each run: the 8 inputs (1 byte), then for how many samples (2 bytes).
        for new, count in struct.iter_unpack("<BH", packet["runs"]):
            changed = new ^ value         # the bits (channels) that changed
            if changed:
                for ch in range(CHANNELS):
                    if changed >> ch & 1:
                        edges[ch].append(pos)
                r["count"] += bin(changed).count("1")
                value = new
            pos += count
        r["value"], r["pos"] = value, pos
        flags = packet["flags"]
        if r["count"] > MAX_EDGES and not flags & RECORD_LAST:
            self.stop_recording()         # too much for the PC: stop here
            r["too_many"] = True
        if flags & RECORD_LAST:
            self.finish_recording(flags)

    def finish_recording(self, flags):
        """The last record packet came: show the whole recording."""
        r, self.recording = self.recording, None
        rate, n = r["rate"], r["pos"]
        first = r["first"] or 0
        self.traces = [logic_decode.Trace(first >> ch & 1, r["edges"][ch], n)
                       for ch in range(CHANNELS)]
        self.view = {"rate": rate, "trig": None, "n": n, "timer": True}
        self.waiting = None
        # time/div: the smallest one that shows the whole recording
        self.tdiv_index = len(TIME_DIVS) - 1
        for i, step in enumerate(TIME_DIVS):
            if step * 10 * rate >= n:
                self.tdiv_index = i
                break
        self.pan = 0.0
        self.decode()
        self.do_measure()
        recorded = self.nice(n / rate, "s")
        if flags & RECORD_OVERFLOW:
            text = (f"OVERFLOW: too many edges, data lost after {recorded}"
                    " - lower the sample rate (PgDn). Showing what came before.")
        elif r.get("too_many"):
            text = f"Stopped at {recorded}: too many edges for the PC (over {MAX_EDGES:,})"
        elif flags & RECORD_STOPPED:
            text = f"Recording stopped early: {recorded} recorded"
        else:
            text = f"Recorded {recorded}: zoom (wheel, Left/Right) and drag to look around"
        self.message = (text, pygame.time.get_ticks())

    def check_recording(self):
        """No record packet for 2 s: the board is gone (or was reset)."""
        r = self.recording
        if r is not None and pygame.time.get_ticks() - r["last_ms"] > 2000:
            self.cancel_recording("Recording failed: no data from the board")

    def timer_view(self):
        """True while a finished timer recording is on the screen."""
        return self.view is not None and bool(self.view.get("timer"))

    def leave_timer_view(self):
        """Back to the normal (live) captures, with the zoom they had
        before the recording and the trigger (time 0) in the middle."""
        if self.timer_view():
            self.clear()
            self.tdiv_index = self.live_tdiv
            self.pan = 0.0
            self.cursors = None

    def prepare(self):
        """Turn the waiting capture into traces and decoded boxes. This is
        the slow part, so it runs at most 10 times a second."""
        now = pygame.time.get_ticks()
        if self.waiting is None or now - self.shown_ms < UPDATE_MS:
            return
        self.view, self.waiting, self.shown_ms = self.waiting, None, now
        samples = self.view["samples"]
        self.view["n"] = len(samples)
        self.traces = [logic_decode.trace(samples, ch) for ch in range(CHANNELS)]
        self.decode()
        self.do_measure()

    def do_measure(self):
        """Measure the chosen channel (U) of the capture on screen."""
        self.measures = None
        if self.view is not None and self.traces and self.measure_ch is not None:
            self.measures = measure(self.traces[self.measure_ch], self.view["rate"])

    def decode(self):
        """Run every decoder whose wires are assigned to a channel."""
        if self.view is None or not self.traces:
            return
        rate, w, t = self.view["rate"], self.wiring, self.traces
        self.boxes, self.summary = [], []
        baud = BAUDS[self.baud_index]
        # (the lines under the screen show only the first items: a long
        # timer recording can have millions)
        first = lambda boxes: " ".join(b[3] for b in boxes[:100]) or "-"
        if w["UART"] is not None:
            boxes = logic_decode.decode_uart(t[w["UART"]], rate, baud)
            self.boxes += [b + ("UART",) for b in boxes]
            text = logic_decode.uart_text(boxes[:150]) if boxes else "-"
            if rate < 4 * baud:
                text = f"sample rate too low for {baud} baud (need {self.nice(4 * baud, 'S/s')})"
            self.summary.append(f"UART {baud} baud: {text}")
        if w["SCL"] is not None and w["SDA"] is not None:
            boxes = logic_decode.decode_i2c(t[w["SCL"]], t[w["SDA"]])
            self.boxes += [b + ("I2C",) for b in boxes]
            self.summary.append("I2C: " + first(boxes))
        if w["SCK"] is not None and (w["MOSI"] is not None or w["MISO"] is not None):
            pick = lambda signal: t[w[signal]] if w[signal] is not None else None
            boxes = logic_decode.decode_spi(t[w["SCK"]], pick("MOSI"),
                                            pick("MISO"), pick("CS"))
            self.boxes += [b + ("SPI",) for b in boxes]
            mosi = first([b for b in boxes[:400] if b[2] == "MOSI"])
            miso = first([b for b in boxes[:400] if b[2] == "MISO"])
            self.summary.append(f"SPI mode 0: MOSI {mosi}   MISO {miso}")
        # sorted by start, so draw() finds the boxes on the screen quickly
        self.boxes.sort(key=lambda b: b[0])
        self.box_starts = [b[0] for b in self.boxes]
        self.box_longest = max((b[1] - b[0] for b in self.boxes), default=0)
        self.rows = table_rows(self.boxes)
        self.table_top = max(0, min(self.table_top, len(self.rows) - 1))

    # ---- the time axis ----
    @property
    def grid(self):
        """The traces' area: smaller while the data table is shown."""
        if not self.table_on:
            return self.full_grid
        g = self.full_grid
        return pygame.Rect(g.x, g.y, g.width, TABLE_GRID_H)

    # ---- the lanes (one row per shown channel) ----
    def lanes(self):
        """The channels that are shown (ticked), top to bottom."""
        return [ch for ch in range(CHANNELS) if self.shown[ch]]

    @property
    def lane(self):
        """Pixels per lane. Normally 1/8 of the traces' area, so hidden
        channels leave space at the bottom. With "fit rows" (Z) the shown
        lanes share all the space: 2 channels = 2 big lanes."""
        count = len(self.lanes()) if self.fit else CHANNELS
        return self.grid.height / max(count, 1)

    def lane_top(self, ch):
        """The y of the top of channel ch's lane (ch must be shown)."""
        return self.grid.y + self.lanes().index(ch) * self.lane

    def level_y(self, ch):
        """The y of a low (0) and a high (1) on channel ch. Fixed paddings,
        like on a PC logic analyzer, so the trace uses the whole lane at any
        lane height: high just under the name, low just over the strip for
        the decoded boxes and the period arrow."""
        top = self.lane_top(ch)
        return (top + self.lane - PAD_BOTTOM, top + PAD_TOP)

    def channel_at(self, y):
        """The channel whose lane is at height y, or None."""
        row = int((y - self.grid.y) // self.lane)
        lanes = self.lanes()
        return lanes[row] if 0 <= row < len(lanes) else None

    @property
    def time_div(self):
        return TIME_DIVS[self.tdiv_index]

    def rate(self):
        return self.view["rate"] if self.view else RATES[self.rate_index]

    def count(self):
        """Samples in the recording on screen."""
        return self.view["n"] if self.view and "n" in self.view else SAMPLES

    def span(self):
        """Samples across the screen (10 divisions)."""
        return self.time_div * 10 * self.rate()

    def offset(self):
        """The sample at the left edge. With a trigger, the trigger edge
        sits 1 division from the left; the pan keys move from there."""
        trig = self.view["trig"] if self.view else None
        start = trig - self.span() / 10 if trig is not None else 0
        return start + self.pan

    def x_of(self, i):
        return self.grid.x + (i - self.offset()) * self.grid.width / self.span()

    def sample_at(self, x):
        return self.offset() + (x - self.grid.x) * self.span() / self.grid.width

    def zoom(self, step, x=None):
        """Next/previous time/div. The time under x (a pixel; default: the
        middle of the screen) stays where it is, like zooming a map."""
        i = self.tdiv_index + step
        if not 0 <= i < len(TIME_DIVS):
            return
        new_span = TIME_DIVS[i] * 10 * self.rate()
        if step < 0 and new_span < 20:
            return                        # less than 2 samples per division
        if step > 0 and self.span() >= self.count() * 2:
            return                        # the whole capture is already small
        if x is None:
            x = self.grid.centerx
        keep = self.sample_at(x)          # the sample under x now...
        self.tdiv_index = i
        self.pan += keep - self.sample_at(x)   # ...is under x again

    def jump_to(self, sample):
        """Move the picture so this sample is in the middle of the screen."""
        self.pan += sample - self.span() / 2 - self.offset()

    def row_time(self, sample):
        """Seconds from the trigger edge (or from the start, if none)."""
        trig = self.view["trig"] if self.view else None
        return (sample - (trig or 0)) / self.rate()

    # ---- keys and buttons ----
    def timer_button(self):
        """Timer mode's button (shown in the Mode section, which has room)."""
        if self.recording is not None:
            return ("Stop recording", "H", pygame.K_h)
        return ("Timer record", "H", pygame.K_h)

    def buttons(self):
        """The logic analyzer's buttons (same format as Window.buttons)."""
        k = pygame
        signal = SIGNALS[self.selected]
        ch = self.wiring[signal]
        return [
            ("Logic analyzer", [
                ("Time/div -", "Left", k.K_LEFT),
                ("Time/div +", "Right", k.K_RIGHT),
                ("< Move", ",", k.K_COMMA),
                ("Move >", ".", k.K_PERIOD),
                ("Samples/s +", "PgUp", k.K_PAGEUP),
                ("Samples/s -", "PgDn", k.K_PAGEDOWN)]),
            ("Trigger", [
                (f"Edge: {EDGES[self.edge]}", "E", k.K_e),
                (f"Trigger ch{self.trig_ch}", "T", k.K_t),
                (f"Mode: {self.win.trigger_mode}", "Tab", k.K_TAB),
                ("Arm single", "S", k.K_s)]),
            ("Decode", [
                (f"Signal: {SIGNAL_NAMES[signal]}", "I", k.K_i),
                (f"Put on: {'ch%d' % ch if ch is not None else 'off'}", "J", k.K_j),
                (f"UART {BAUDS[self.baud_index]}", "B", k.K_b),
                (f"Test traffic {'ON' if self.test_on else 'OFF'}", "N", k.K_n),
                (f"Cursors {'on' if self.cursors else 'off'}", "K", k.K_k),
                ("Clear screen", "C", k.K_c)]),
            ("Analyze", [
                (f"Data table {'on' if self.table_on else 'off'}", "V", k.K_v),
                ("Export CSV", "W", k.K_w),
                ("Measure " + (f"ch{self.measure_ch}" if self.measure_ch is not None
                               else "off"), "U", k.K_u),
                (f"Fit rows {'on' if self.fit else 'off'}", "Z", k.K_z)]),
        ]

    def key(self, k):
        """A key in logic mode. Returns True if it was a logic key."""
        on = True                          # (we are in logic mode)
        if k in (pygame.K_TAB, pygame.K_s):
            self.leave_timer_view()        # back to live; the window does the rest
            return False
        if k == pygame.K_h:                # timer mode: type the seconds / stop
            if self.recording is not None:
                self.stop_recording()
            else:
                self.win.entry = ("H", "")
            return True
        if self.timer_view() and k in (
                pygame.K_c, pygame.K_PAGEUP, pygame.K_PAGEDOWN, pygame.K_e,
                pygame.K_t, pygame.K_n):
            # live settings: go back to the live captures first
            self.leave_timer_view()
            if k == pygame.K_c:
                return True
        if self.recording is not None and k in (
                pygame.K_PAGEUP, pygame.K_PAGEDOWN, pygame.K_e, pygame.K_t,
                pygame.K_n):
            # these send new settings, which would stop the recording
            self.message = ("Recording: press H to stop it first", pygame.time.get_ticks())
            return True
        if k == pygame.K_LEFT:
            self.zoom(-1)
        elif k == pygame.K_RIGHT:
            self.zoom(+1)
        elif k == pygame.K_COMMA:          # see what came earlier
            self.pan -= self.span() / 4
        elif k == pygame.K_PERIOD:         # see what came later
            self.pan += self.span() / 4
        elif k in (pygame.K_PAGEUP, pygame.K_PAGEDOWN):
            step = 1 if k == pygame.K_PAGEUP else -1
            if 0 <= self.rate_index + step < len(RATES):
                self.rate_index += step
                self.pan = 0.0
                self.send(on)
        elif k == pygame.K_e:              # none -> rising -> falling -> any
            self.edge = (self.edge + 1) % len(EDGES)
            self.send(on)
        elif k == pygame.K_t:
            self.trig_ch = (self.trig_ch + 1) % CHANNELS
            self.send(on)
        elif k == pygame.K_n:
            self.test_on = not self.test_on
            self.send(on)
        elif k == pygame.K_i:              # choose a signal...
            self.selected = (self.selected + 1) % len(SIGNALS)
        elif k == pygame.K_j:              # ...and its channel: off, ch0..ch7
            signal = SIGNALS[self.selected]
            ch = self.wiring[signal]
            self.wiring[signal] = 0 if ch is None else (ch + 1 if ch < 7 else None)
            self.decode()
        elif k == pygame.K_b:
            self.baud_index = (self.baud_index + 1) % len(BAUDS)
            self.decode()
        elif k == pygame.K_k:
            if self.cursors:
                self.cursors = None
            else:                          # two cursors at 30 % and 60 %
                self.cursors = [self.sample_at(self.grid.x + self.grid.width * f)
                                for f in (0.3, 0.6)]
        elif k == pygame.K_c:
            self.clear()
        elif k == pygame.K_v:              # data table on/off
            self.table_on = not self.table_on
        elif k == pygame.K_w:
            self.export_csv()
        elif k == pygame.K_u:              # measure: ch0 .. ch7, off
            ch = self.measure_ch
            self.measure_ch = 0 if ch is None else (ch + 1 if ch < 7 else None)
            self.do_measure()
        elif k in (pygame.K_UP, pygame.K_DOWN):
            if self.table_on:              # scroll the data table
                self.scroll(-5 if k == pygame.K_UP else 5)
        elif pygame.K_0 <= k <= pygame.K_7:   # show / hide one channel
            ch = k - pygame.K_0
            self.shown[ch] = not self.shown[ch]
        elif k == pygame.K_HOME:           # "All": show every channel
            self.shown = [True] * CHANNELS
        elif k == pygame.K_END:            # "Clear": hide every channel
            self.shown = [False] * CHANNELS
        elif k == pygame.K_z:              # fit the shown lanes to the height
            self.fit = not self.fit
        else:
            return False
        return True

    def scroll(self, rows):
        last = max(len(self.rows) - self.table_rows_shown(), 0)
        self.table_top = max(0, min(self.table_top + rows, last))

    def export_csv(self):
        """Save the data table as a CSV file (opens in Excel, LibreOffice
        or any text editor) in captures/, with the date and time in its name."""
        if not self.rows:
            self.message = ("Nothing decoded: nothing to save", pygame.time.get_ticks())
            return
        os.makedirs(CAPTURE_DIR, exist_ok=True)
        name = time.strftime("logic_%Y%m%d_%H%M%S.csv")
        trig = self.view["trig"] is not None
        with open(os.path.join(CAPTURE_DIR, name), "w", newline="") as f:
            out = csv.writer(f)
            out.writerow(["time_s_from_" + ("trigger" if trig else "start"),
                          "sample", "protocol", "event", "value_hex", "info"])
            for sample, protocol, event, value, info in self.rows:
                out.writerow([f"{self.row_time(sample):.9f}", sample, protocol,
                              event, value, info])
        self.message = (f"Saved {len(self.rows)} rows to captures/{name}",
                        pygame.time.get_ticks())

    def mouse(self, event):
        """Left button: grab a cursor line (within 10 pixels, cursors on),
        or drag the picture left/right (pan), or click a table row."""
        if event.type == pygame.MOUSEBUTTONUP:
            self.dragging = None
            return
        x, y = event.pos
        g = self.grid
        if event.type == pygame.MOUSEBUTTONDOWN:
            self.dragging = None
            if self.table_on and self.table_rect().collidepoint(x, y):
                self.click_row(y)
                return
            if not g.collidepoint(x, y) or self.view is None:
                return
            if self.cursors:
                distance, n = min((abs(x - self.x_of(t)), n)
                                  for n, t in enumerate(self.cursors))
                if distance <= 10:
                    self.dragging = n
            if self.dragging is None:
                self.dragging = "pan"
                self.drag_from = (x, self.pan)
        if self.dragging == "pan":
            # The picture follows the mouse: moving it right by w pixels
            # shows what came w pixels' worth of samples earlier.
            x0, pan0 = self.drag_from
            self.pan = pan0 - (x - x0) * self.span() / g.width
        elif self.dragging is not None:
            x = min(max(x, g.x), g.right)
            self.cursors[self.dragging] = self.sample_at(x)

    def wheel(self, steps, pos):
        """Mouse wheel: over the traces it zooms around the mouse pointer,
        over the data table it scrolls. steps > 0 = wheel turned away."""
        if self.table_on and self.table_rect().collidepoint(pos):
            self.scroll(-3 * steps)
        elif self.grid.collidepoint(pos):
            for _ in range(min(abs(steps), 3)):
                self.zoom(-1 if steps > 0 else +1, pos[0])

    # ---- drawing ----
    def lane_names(self):
        """For each channel, the signals assigned to it, e.g. ['SDA']."""
        names = [[] for _ in range(CHANNELS)]
        for signal in SIGNALS:
            if self.wiring[signal] is not None:
                names[self.wiring[signal]].append(signal)
        return names

    def draw(self):
        self.prepare()
        win, g = self.win, self.grid
        screen = win.screen
        self.draw_ruler()                 # vertical lines + time labels
        pygame.draw.rect(screen, GRID, g.inflate(1, 1), 1)   # the frame
        lanes = self.lanes()
        for row in range(len(lanes) + 1):  # solid dividers between the lanes
            y = g.y + row * self.lane
            pygame.draw.line(screen, LANE_LINE, (g.x, y), (g.right, y), 2)
        names = self.lane_names()
        for ch in lanes:
            # the signal name(s) in the channel's colour, then small grey
            # "ch0 A5", then "trig" on the trigger channel
            name = " + ".join(SIGNAL_NAMES[s] for s in names[ch]) or UNUSED
            y = self.lane_top(ch) + 1
            label = win.small.render(name, True, CH_COLORS[ch])
            screen.blit(label, (g.x + 4, y))
            pins = win.small.render(f"ch{ch} {PINS[ch]}", True, GREY)
            x = g.x + 12 + label.get_width()
            screen.blit(pins, (x, y))
            timer = self.recording is not None or (self.view and self.view.get("timer"))
            if ch == self.trig_ch and self.edge and not timer:
                win.text("trig", x + pins.get_width() + 8, y, WHITE, win.small)
        if self.view is None:
            if self.recording is not None:
                self.check_recording()
            r = self.recording
            if r is not None:              # timer mode: how far we are
                done = r["pos"] / r["rate"]
                text = (f"Recording...  {done:.1f} s of {r['seconds']:g} s"
                        f"   ({r['count']:,} edges)   H = stop")
            else:
                text = "Waiting for logic data from the board..."
            win.text(text, g.x + 250, g.centery)
            self.draw_info()
            return
        if not lanes:
            win.text("All channels are hidden: tick a box under Digital "
                     "(keys 0-7, Home = all)", g.x + 120, g.centery)

        screen.set_clip(g.inflate(1, 1))
        first, last = self.offset(), self.offset() + self.span()
        for ch, line in enumerate(self.traces):
            if self.shown[ch]:
                self.draw_trace(ch, line, first, last)
        # the boxes on the screen: they are sorted by start, so bisect
        # finds the first and the last one quickly
        lo = bisect.bisect_left(self.box_starts, first - self.box_longest)
        hi = bisect.bisect_right(self.box_starts, last)
        if hi - lo > 1500:                 # thousands: unreadable and slow
            win.text("zoom in to see the decoded boxes", g.x + 8, g.bottom - 20,
                     GREY, win.small)
            lo = hi
        for start, end, signal, text, protocol in self.boxes[lo:hi]:
            if end >= first and start <= last:
                self.draw_box(start, end, names, signal, text, protocol)
        if self.view["trig"] is not None:  # trigger point: a dashed line
            x = self.x_of(self.view["trig"])
            for y in range(g.y, g.bottom, 12):
                pygame.draw.line(screen, WHITE, (x, y), (x, y + 5))
            win.text("T", x + 3, g.bottom - 18, WHITE, win.small)
        screen.set_clip(None)
        if self.cursors:
            self.draw_cursors()
        pos = self.mouse_pos()
        if pos is not None:
            self.draw_hover(pos)
        self.draw_info()

    # ---- the time ruler ----
    def time_zero(self):
        """The sample that is time 0: the trigger edge (like on a PC logic
        analyzer), or the start of the recording when there is none."""
        if self.view is not None and self.view["trig"] is not None:
            return self.view["trig"]
        return 0

    def draw_ruler(self):
        """Vertical grid lines, one per time/div, fixed to a moment in the
        recording (not to the screen): when you pan, they move with the
        traces, when you zoom, they get closer or further apart until the
        time/div changes. Each line has its time above the grid, measured
        from the trigger (negative = before it). The time/div steps are
        1-2-5 (10 us, 20 us, 50 us, ...), so there are always about 10
        lines. Between two lines, 4 small ticks show fifths."""
        win, g = self.win, self.grid
        step = self.time_div                         # seconds between lines
        per_line = step * self.rate()                # samples between lines
        zero = self.time_zero()
        first = self.offset()
        k_first = math.floor((first - zero) / per_line)
        k_last = math.ceil((first + self.span() - zero) / per_line)
        for k in range(k_first, k_last + 1):
            for fifth in range(1, 5):                # the small ticks
                x = self.x_of(zero + (k + fifth / 5) * per_line)
                if g.x < x < g.right:
                    pygame.draw.line(win.screen, GREY, (x, g.y - 2), (x, g.y))
            x = self.x_of(zero + k * per_line)
            if not g.x - 0.5 <= x <= g.right + 0.5:
                continue
            for y in range(g.y, g.bottom, 8):        # dashed: 4 on, 4 off
                pygame.draw.line(win.screen, DASH_LINE, (x, y), (x, min(y + 3, g.bottom)))
            pygame.draw.line(win.screen, GREY, (x, g.y - 4), (x, g.y))
            text = ruler_text(k * step, step)
            label = win.small.render(text, True, WHITE if k == 0 else GREY)
            # centred on the line, but not past the ends of the grid
            lx = min(max(x - label.get_width() / 2, g.x - 15),
                     g.right + 15 - label.get_width())
            win.screen.blit(label, (lx, g.y - 19))

    # ---- the pop-up under the mouse ----
    def mouse_pos(self):
        """Where the mouse is, or None: no pop-up while a button is held
        (dragging a cursor or the picture) or the window has no mouse."""
        if (self.dragging is not None or not pygame.mouse.get_focused()
                or any(pygame.mouse.get_pressed())):
            return None
        return pygame.mouse.get_pos()

    def hover_info(self, pos):
        """The pulse under the mouse pointer, or None if the pointer is not
        on a trace. A pulse runs from the edge before the pointer ("start")
        to the edge after it ("end"); the period runs on to the next edge
        in the same direction as "start" ("after"). Times are in seconds,
        None = can't tell (no edge there, or the recording ends)."""
        g = self.grid
        if self.view is None or not self.traces or not g.collidepoint(pos):
            return None
        ch = self.channel_at(pos[1])
        if ch is None:
            return None                   # below the last shown lane
        line = self.traces[ch]
        edges = line.edges
        s = int(self.sample_at(pos[0]))
        if not 0 <= s < len(line):
            return None                   # left of / right of the recording
        i = bisect.bisect_right(edges, s) # edges[i - 1] <= s < edges[i]
        start = edges[i - 1] if i > 0 else None
        end = edges[i] if i < len(edges) else None
        after = edges[i + 1] if start is not None and i + 1 < len(edges) else None
        rate = self.view["rate"]
        level = line.at(s)
        width = (end - start) / rate if start is not None and end is not None else None
        period = (after - start) / rate if after is not None else None
        # duty = how long it is high, out of one period
        high = width if level else (period - width if period else None)
        return {"ch": ch, "level": level, "start": start, "end": end,
                "after": after, "width": width, "period": period,
                "freq": 1 / period if period else None,
                "duty": 100 * high / period if period else None}

    def draw_hover(self, pos):
        """Draw an arrow over the width of the pulse under the mouse (above
        the trace) and one over the whole period (below the trace), and a
        small box with width, period, frequency and duty cycle."""
        h = self.hover_info(pos)
        if h is None:
            return
        win, g, lane = self.win, self.grid, self.lane
        line = self.traces[h["ch"]]
        top = self.lane_top(h["ch"])
        low, high = self.level_y(h["ch"])
        x1 = self.x_of(h["start"] if h["start"] is not None else 0)
        x2 = self.x_of(h["end"] if h["end"] is not None else len(line) - 1)
        win.screen.set_clip(g)
        if h["width"] is not None:         # above the high level of the trace
            self.draw_arrow(x1, x2, high - 7, time_text(h["width"]))
        if h["period"] is not None:        # below the low level of the trace
            self.draw_arrow(x1, self.x_of(h["after"]), low + 7,
                            time_text(h["period"]))
        win.screen.set_clip(None)

        show = lambda value, fmt: fmt(value) if value is not None else "-"
        name = " + ".join(SIGNAL_NAMES[s] for s in self.lane_names()[h["ch"]]) or UNUSED
        lines = [f"{name} (ch{h['ch']})",
                 f"width  {show(h['width'], time_text)} "
                 f"({'high' if h['level'] else 'low'})",
                 f"period {show(h['period'], time_text)}",
                 f"freq   {show(h['freq'], lambda v: self.nice(v, 'Hz'))}",
                 f"duty   {show(h['duty'], lambda v: f'{v:.1f} %')}"]
        # Under the lane (or over it, near the bottom), so the box never
        # covers the arrows; and not past the right end of the grid. A big
        # lane (fit rows) that fills the screen: inside it, in the middle.
        box = pygame.Rect(pos[0] + 12, top + lane + 4, 180, 6 + 17 * len(lines))
        if box.bottom > g.bottom:
            box.bottom = top - 4
        if box.top < g.y:
            box.centery = top + lane / 2
        box.right = min(box.right, g.right)
        pygame.draw.rect(win.screen, BLACK, box)
        color = CH_COLORS[h["ch"]]          # in the colour of that channel
        pygame.draw.rect(win.screen, color, box, 1)
        for i, text in enumerate(lines):
            win.text(text, box.x + 6, box.y + 3 + 17 * i,
                     color if i == 0 else WHITE, win.small)

    def draw_arrow(self, x1, x2, y, text):
        """A double-ended arrow |<-- text -->| from x1 to x2 at height y."""
        screen, color = self.win.screen, ARROW_COLOR
        pygame.draw.line(screen, color, (x1, y), (x2, y))
        for x, d in ((x1, 1), (x2, -1)):   # the two arrow heads and end bars
            pygame.draw.line(screen, color, (x, y - 4), (x, y + 4))
            pygame.draw.polygon(screen, color, [(x, y), (x + 5 * d, y - 3),
                                                (x + 5 * d, y + 3)])
        # the arrow is dark grey; its text is lighter so it stays readable
        label = self.win.small.render(text, True, WHITE)
        w, h = label.get_size()
        if x2 - x1 > w + 16:               # fits: in the middle, over the line
            lx = (x1 + x2) / 2 - w / 2
        else:                              # too short: to the right of it
            lx = x2 + 6
        pygame.draw.rect(screen, BLACK, (lx - 2, y - h / 2, w + 4, h))
        screen.blit(label, (lx, y - h / 2))

    def draw_trace(self, ch, line, first, last):
        """One channel: high = up, low = down, a vertical step at each
        change. Only the changes on the screen are drawn (bisect finds
        them), so this is quick. Zoomed far out on a long recording there
        can be many changes per pixel: then each pixel column with changes
        becomes one vertical bar, like on a PC logic analyzer."""
        y_of = self.level_y(ch)            # (y of level 0, y of level 1)
        start = max(int(first), 0)
        end = min(int(last) + 1, len(line) - 1)
        if start >= len(line) or end <= 0:
            return
        edges, screen, color = line.edges, self.win.screen, CH_COLORS[ch]
        lo = bisect.bisect_right(edges, start)   # the first edge after start
        hi = bisect.bisect_right(edges, end)
        level = line.at(start)
        g = self.grid
        if hi - lo > g.width:              # more changes than pixels
            per_px = self.span() / g.width       # samples per pixel column
            x0 = max(self.x_of(start), g.x)      # where the flat part began
            k = lo
            for px in range(int(x0) - g.x, g.width):
                k_next = bisect.bisect_right(edges, first + (px + 1) * per_px, k)
                if k_next > k:             # changes in this column: a bar
                    x = g.x + px
                    if x > x0:
                        pygame.draw.line(screen, color, (x0, y_of[level]), (x, y_of[level]))
                    pygame.draw.line(screen, color, (x, y_of[1]), (x, y_of[0]))
                    level, k, x0 = line.after(k_next - 1), k_next, x + 1
                if k >= hi:
                    break
            pygame.draw.line(screen, color, (x0, y_of[level]),
                             (self.x_of(end), y_of[level]))
            return
        points = [(self.x_of(start), y_of[level])]
        for k in range(lo, hi):
            x = self.x_of(edges[k])
            new = line.after(k)
            points += [(x, y_of[level]), (x, y_of[new])]
            level = new
        points.append((self.x_of(end), y_of[level]))
        pygame.draw.lines(screen, color, False, points, 1)

    def draw_box(self, start, end, names, signal, text, protocol):
        """A decoded item: a box under the trace of its signal."""
        ch = self.wiring.get(signal)
        if ch is None or not self.shown[ch]:
            return                        # (still decoded: see the table)
        win, color = self.win, BOX_COLORS[protocol]
        # in the strip under the low level, at the bottom of the lane
        height = BOX_H
        top = self.lane_top(ch) + self.lane - height - 2
        x1, x2 = self.x_of(start), self.x_of(end + 1)
        if start == end:                  # a START/STOP mark: a small flag
            label = win.small.render(text, True, BLACK)
            rect = pygame.Rect(x1 - 1, top, label.get_width() + 6, height)
        else:
            label = win.small.render(text, True, color)
            rect = pygame.Rect(x1, top, x2 - x1, height)
        if start == end:
            pygame.draw.rect(win.screen, color, rect, border_radius=3)
        else:
            pygame.draw.rect(win.screen, BLACK, rect)
            pygame.draw.rect(win.screen, color, rect, 1, border_radius=3)
        old_clip = win.screen.get_clip()
        win.screen.set_clip(rect.clip(old_clip))   # text longer than the box: cut
        win.screen.blit(label, (rect.centerx - label.get_width() / 2
                                if label.get_width() < rect.width - 4 else rect.x + 3,
                                rect.y + 1))
        win.screen.set_clip(old_clip)

    def draw_cursors(self):
        win, g = self.win, self.grid
        rate = self.view["rate"]
        trig = self.view["trig"]
        for n, t in enumerate(self.cursors):
            x = self.x_of(t)
            if g.x <= x <= g.right:
                pygame.draw.line(win.screen, CURSOR_COLOR, (x, g.y), (x, g.bottom))
                win.text(f"t{n + 1}", x + 3, g.y + 2, CURSOR_COLOR, win.small)
        t1, t2 = self.cursors
        dt = abs(t2 - t1) / rate
        lines = [f"dt = {self.nice(dt, 's')}   1/dt = {self.nice(1 / dt, 'Hz') if dt else '-'}"]
        if trig is not None:              # times from the trigger edge
            lines += [f"t{n + 1} = {'+' if t >= trig else '-'}"
                      f"{self.nice(abs(t - trig) / rate, 's')} from trigger"
                      for n, t in enumerate(self.cursors)]
        width, height = 290, 4 + 20 * len(lines)
        box = pygame.Rect(g.right - width - 4, g.y + 4, width, height)
        pygame.draw.rect(win.screen, BLACK, box)
        pygame.draw.rect(win.screen, CURSOR_COLOR, box, 1)
        for i, line in enumerate(lines):
            win.text(line, box.x + 6, box.y + 4 + 20 * i, CURSOR_COLOR, win.small)

    def draw_info(self):
        """Under the screen: the settings, then what was decoded."""
        win = self.win
        rate = self.rate()
        count = self.count()
        y = self.grid.bottom + 10
        timer = self.recording is not None or bool(self.view and self.view.get("timer"))
        if self.recording is not None:
            status = "TIMER: recording, H = stop"
        elif timer:
            status = "TIMER recording (C = live)"
        elif self.edge == 0:
            status = "free running (no trigger)"
        elif win.trigger_mode == "Single":
            status = ("Single: ARMED, waiting for trigger" if win.single_armed
                      else "Single: STOPPED (S = arm again)")
        elif self.found_trigger:
            status = f"{win.trigger_mode}: triggered"
        else:
            status = f"{win.trigger_mode}: waiting for trigger"
        trig = "" if self.edge == 0 or timer else f"trig ch{self.trig_ch} {EDGES[self.edge]}  "
        win.text(f"{self.nice(self.time_div, 's')}/div  {self.nice(rate, 'S/s')} "
                 f"({self.nice(count / rate, 's')} recorded)  {trig}{status}"
                 f"{'  TEST TRAFFIC' if self.test_on else ''}"
                 f"{'  PAUSED' if win.paused else ''}", self.grid.x, y)
        if self.measure_ch is not None:
            win.text(self.measure_text(), self.grid.x, y + 22, MEASURE_COLOR)
            y += 22
        if self.table_on:
            self.draw_table()
        else:
            room = self.grid.width // win.font.size("0")[0]     # characters that fit
            for i, line in enumerate(self.summary):     # UART, I2C, SPI lines
                win.text(line[:room], self.grid.x, y + 22 + 20 * i, BOX_COLORS[
                    "UART" if line.startswith("UART") else "I2C" if line.startswith("I2C") else "SPI"])
        text, when = self.message          # e.g. "Saved ..." for 8 seconds
        if text and pygame.time.get_ticks() - when < 8000 and win.entry is None:
            win.text(text, self.grid.x, self.full_grid.bottom + 154, WHITE)

    def measure_text(self):
        """The measurement line, "-" where there are not enough edges."""
        names = self.lane_names()[self.measure_ch]
        name = " + ".join(SIGNAL_NAMES[s] for s in names) or UNUSED
        head = f"ch{self.measure_ch} {name}:"
        m = self.measures
        if m is None:
            return head + " -"
        show = lambda key, fmt: fmt(m[key]) if m[key] is not None else "-"
        # Kept short so the line fits under the traces.
        return (f"{head} {show('freq', lambda v: self.nice(v, 'Hz'))}"
                f"  T {show('period', time_text)}"
                f"  duty {show('duty', lambda v: f'{v:.1f} %')}"
                f"  high {show('high', time_text)}  low {show('low', time_text)}"
                f"  {m['edges']} edges")

    # ---- the data table ----
    def table_rect(self):
        """The data table's area, under the (smaller) traces and the status
        line (and the measurement line, when it is on)."""
        top = self.grid.bottom + (54 if self.measure_ch is not None else 32)
        return pygame.Rect(self.grid.x, top, self.grid.width,
                           self.full_grid.bottom + 150 - top)

    def table_rows_shown(self):
        return (self.table_rect().height - 2 * ROW_H - 4) // ROW_H

    def click_row(self, y):
        """A click on a row: move the picture to that row's time."""
        i = self.table_top + int((y - self.table_rect().y - 2 * ROW_H - 4) // ROW_H)
        if y >= self.table_rect().y + 2 * ROW_H + 4 and i < len(self.rows):
            self.picked = self.rows[i][0]
            self.jump_to(self.picked)

    def draw_table(self):
        """One row per decoded item: time, protocol, event, value, info.
        Rows on the screen right now get a lighter background; the row
        clicked last gets a frame."""
        win, box = self.win, self.table_rect()
        screen = win.screen
        shown = self.table_rows_shown()
        first, last = self.offset(), self.offset() + self.span()
        columns = (0, 120, 200, 290, 470)
        n = len(self.rows)
        end = min(self.table_top + shown, n)
        win.text(f"Decoded data: rows {self.table_top + 1 if n else 0}-{end} of {n}   "
                 "wheel/Up/Down = scroll, click = go there, W = save CSV",
                 box.x, box.y, GREY, win.small)
        for col, head in zip(columns, ("Time", "Protocol", "Event", "Value (hex)", "Info")):
            win.text(head, box.x + 4 + col, box.y + ROW_H, WHITE, win.small)
        y = box.y + 2 * ROW_H + 2
        pygame.draw.line(screen, GRID, (box.x, y), (box.right, y))
        y += 2
        for sample, protocol, event, value, info in self.rows[self.table_top:end]:
            row = pygame.Rect(box.x, y, box.width - 8, ROW_H)
            if first <= sample <= last:
                pygame.draw.rect(screen, (28, 32, 42), row)
            if sample == self.picked:
                pygame.draw.rect(screen, CURSOR_COLOR, row, 1)
            cells = (time_text(self.row_time(sample)), protocol, event, value, info)
            for col, cell in zip(columns, cells):
                win.text(cell, box.x + 4 + col, y + 1, BOX_COLORS[protocol], win.small)
            y += ROW_H
        if n > shown:                      # a scroll bar on the right
            track = pygame.Rect(box.right - 5, box.y + 2 * ROW_H + 4, 4, shown * ROW_H)
            pygame.draw.rect(screen, GRID, track)
            bar_h = max(track.height * shown / n, 8)
            bar_y = track.y + (track.height - bar_h) * self.table_top / max(n - shown, 1)
            pygame.draw.rect(screen, GREY, (track.x, bar_y, 4, bar_h))

    def draw_channel_boxes(self, x, y, width):
        """The "Digital" row in the right-hand panel, like on a PC logic
        analyzer: the title with All and Clear on the right, then one tick
        box per channel. A ticked box is filled with its channel's colour,
        an empty one is only an outline. Each box is a button for its key
        (0..7), so a click does the same as the key."""
        win = self.win
        win.text("Digital", x, y, WHITE, win.small)
        right = x + width                  # the right end of the panel
        for text, key in (("Clear  End", pygame.K_END), ("All  Home", pygame.K_HOME)):
            label = win.small.render(text, True, WHITE)
            rect = pygame.Rect(right - label.get_width() - 12, y - 1,
                               label.get_width() + 10, 17)
            pygame.draw.rect(win.screen, (30, 34, 44), rect, border_radius=3)
            pygame.draw.rect(win.screen, GRID, rect, 1, border_radius=3)
            win.screen.blit(label, (rect.x + 5, rect.y))
            win.button_rects.append((rect, key))
            right = rect.x - 2
        y += 20
        for ch in range(CHANNELS):
            rect = pygame.Rect(x + ch * 26, y, 20, 20)
            if self.shown[ch]:             # ticked: filled, a dark number
                pygame.draw.rect(win.screen, CH_COLORS[ch], rect, border_radius=3)
                color = BLACK
            else:                          # not ticked: an outline
                pygame.draw.rect(win.screen, CH_COLORS[ch], rect, 1, border_radius=3)
                color = GREY
            number = win.small.render(str(ch), True, color)
            win.screen.blit(number, (rect.centerx - number.get_width() / 2, rect.y + 2))
            win.button_rects.append((rect, pygame.K_0 + ch))
        win.text("keys 0-7", x + CHANNELS * 26 + 4, y + 2, GREY, win.small)

    def draw_wiring_table(self, x, y):
        """The wiring table in the right-hand panel: one row per channel,
        following the I/J assignment. "Board sends it on" is the test
        traffic pin (N) for that signal."""
        win = self.win
        columns = (x, x + 84, x + 182)
        win.text("Wiring (I / J change it)", x, y, WHITE, win.small)
        y += 18
        for col, head in zip(columns, ("Signal", "Board sends", "You read on")):
            win.text(head, col, y, GREY, win.small)
        y += 17
        pygame.draw.line(win.screen, GRID, (x, y), (x + 280, y))
        names = self.lane_names()
        for ch in range(CHANNELS):
            y += 1
            signals = names[ch]
            if signals:
                cells = (" + ".join(SIGNAL_NAMES[s] for s in signals),
                         " + ".join(TEST_PINS[s] for s in signals),
                         f"{PINS[ch]} (ch{ch})")
                color = WHITE
            else:
                cells, color = (UNUSED, "-", f"{PINS[ch]} (ch{ch})"), GREY
            for col, cell in zip(columns, cells):
                win.text(cell, col, y, color, win.small)
            y += 17


def read_logic_extra(buffer, start):
    """The 6 bytes after a logic packet's header (see scope.c)."""
    trig, mode, ch, flags, rate_index = struct.unpack_from("<HBBBB", buffer, start + 54)
    return {"trig": trig if flags & 1 else None, "trig_mode": mode, "trig_ch": ch,
            "test_on": bool(flags & 2), "rate_index": rate_index}
