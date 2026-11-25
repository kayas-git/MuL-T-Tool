"""logic_view.py - the logic analyzer screen of funcgen_window.py.

The board records 8 digital inputs (PC0..PC7) at up to 10 million samples
per second and sends them in a "logic packet" (see scope.c). This file:
  - draws the 8 channels as stacked 0/1 traces with their names,
  - zooms (time/div) and pans the picture, and has two time cursors,
  - decodes UART, I2C and SPI (logic_decode.py) and writes the bytes in
    boxes under the traces,
  - lets you choose which channel carries which signal (I and J keys),
  - builds the 'L' message that tells the board the logic settings.

funcgen_window.py owns the window, the serial link and the trigger mode
(Auto / Normal / Single, Tab and S keys): it calls this class in logic mode.
"""

import struct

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
# time/div steps, 1-2-5 like an oscilloscope: 100 ns .. 100 ms
TIME_DIVS = [round(m * 10.0 ** e, 9) for e in range(-7, 0) for m in (1, 2, 5)][:-2]

WHITE, GREY, GRID, BLACK = (230, 230, 230), (140, 140, 150), (45, 50, 60), (10, 12, 16)
TRACE = (80, 255, 120)
CURSOR_COLOR = (230, 120, 255)
BOX_COLORS = {"UART": (255, 200, 80), "I2C": (110, 190, 255), "SPI": (255, 120, 200)}
UPDATE_MS = 100                    # redraw a new capture at most 10x a second


def logic_command(on, rate_index, edge, trig_ch, test_on):
    """The 7 bytes of the 'L' message (see scope.c): 'L', logic mode on,
    rate index, trigger mode, trigger channel, test traffic on, check =
    the 5 bytes after 'L' added up (low 8 bits)."""
    body = bytes([on, rate_index, edge, trig_ch, test_on])
    return b"L" + body + bytes([sum(body) & 0xFF])


class LogicAnalyzer:
    def __init__(self, win, grid, nice):
        self.win = win                    # the main window (screen, fonts, link)
        self.grid = grid                  # pygame.Rect of the drawing area
        self.nice = nice                  # number formatter: nice(1500, "Hz")
        self.lane = grid.height / CHANNELS    # pixels per channel
        self.rate_index = 7               # 2 MS/s
        self.tdiv_index = TIME_DIVS.index(50e-6)   # 50 us/div: I2C + SPI + some UART
        self.pan = 0.0                    # samples moved left (+) or right (-)
        self.edge = 2                     # trigger on a falling edge...
        self.trig_ch = 0                  # ...of ch0 (a UART start bit)
        self.test_on = False              # the board's test traffic
        self.wiring = dict(DEFAULT_WIRING)
        self.selected = 0                 # the signal I/J change (index in SIGNALS)
        self.baud_index = BAUDS.index(115200)
        self.cursors = None               # None, or [t1, t2] in samples
        self.dragging = None              # 0 or 1 while dragging a cursor
        self.sent_ms = -10_000            # when we last sent 'L'
        self.waiting = None               # newest capture to show (not drawn yet)
        self.shown_ms = 0
        self.view = None                  # the capture on screen (a packet dict)
        self.found_trigger = False
        self.traces = []                  # per channel: (levels, edge list)
        self.boxes = []                   # decoded boxes, see logic_decode.py
        self.summary = []                 # decoded text lines under the screen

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

    def prepare(self):
        """Turn the waiting capture into traces and decoded boxes. This is
        the slow part, so it runs at most 10 times a second."""
        now = pygame.time.get_ticks()
        if self.waiting is None or now - self.shown_ms < UPDATE_MS:
            return
        self.view, self.waiting, self.shown_ms = self.waiting, None, now
        samples = self.view["samples"]
        self.traces = []
        for ch in range(CHANNELS):
            line = logic_decode.levels(samples, ch)
            self.traces.append((line, logic_decode.edges(line)))
        self.decode()

    def decode(self):
        """Run every decoder whose wires are assigned to a channel."""
        if self.view is None:
            return
        samples, rate, w = self.view["samples"], self.view["rate"], self.wiring
        self.boxes, self.summary = [], []
        baud = BAUDS[self.baud_index]
        if w["UART"] is not None:
            boxes = logic_decode.decode_uart(samples, rate, w["UART"], baud)
            self.boxes += [b + ("UART",) for b in boxes]
            text = logic_decode.uart_text(boxes) if boxes else "-"
            if rate < 4 * baud:
                text = f"sample rate too low for {baud} baud (need {self.nice(4 * baud, 'S/s')})"
            self.summary.append(f"UART {baud} baud: {text}")
        if w["SCL"] is not None and w["SDA"] is not None:
            boxes = logic_decode.decode_i2c(samples, w["SCL"], w["SDA"])
            self.boxes += [b + ("I2C",) for b in boxes]
            self.summary.append("I2C: " + (" ".join(b[3] for b in boxes) or "-"))
        if w["SCK"] is not None and (w["MOSI"] is not None or w["MISO"] is not None):
            boxes = logic_decode.decode_spi(samples, w["SCK"], w["MOSI"],
                                            w["MISO"], w["CS"])
            self.boxes += [b + ("SPI",) for b in boxes]
            mosi = " ".join(b[3] for b in boxes if b[2] == "MOSI") or "-"
            miso = " ".join(b[3] for b in boxes if b[2] == "MISO") or "-"
            self.summary.append(f"SPI mode 0: MOSI {mosi}   MISO {miso}")

    # ---- the time axis ----
    @property
    def time_div(self):
        return TIME_DIVS[self.tdiv_index]

    def rate(self):
        return self.view["rate"] if self.view else RATES[self.rate_index]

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

    def zoom(self, step):
        """Next/previous time/div, keeping the middle of the screen still."""
        i = self.tdiv_index + step
        if not 0 <= i < len(TIME_DIVS):
            return
        new_span = TIME_DIVS[i] * 10 * self.rate()
        if step < 0 and new_span < 20:
            return                        # less than 2 samples per division
        if step > 0 and self.span() >= SAMPLES * 2:
            return                        # the whole capture is already small
        self.pan += (self.span() - new_span) / 2
        self.tdiv_index = i

    # ---- keys and buttons ----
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
        ]

    def key(self, k):
        """A key in logic mode. Returns True if it was a logic key."""
        on = True                          # (we are in logic mode)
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
        elif k in (pygame.K_UP, pygame.K_DOWN):
            pass                           # volts/div: nothing here
        else:
            return False
        return True

    def mouse(self, event):
        """Drag a cursor (the nearest one, within 10 pixels)."""
        if event.type == pygame.MOUSEBUTTONUP:
            self.dragging = None
            return
        if not self.cursors:
            return
        x = event.pos[0]
        if event.type == pygame.MOUSEBUTTONDOWN:
            distance, n = min((abs(x - self.x_of(t)), n) for n, t in enumerate(self.cursors))
            self.dragging = n if distance <= 10 else None
        if self.dragging is not None:
            x = min(max(x, self.grid.x), self.grid.right)
            self.cursors[self.dragging] = self.sample_at(x)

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
        for i in range(11):               # 10 divisions across
            x = g.x + i * g.width / 10
            pygame.draw.line(screen, GRID, (x, g.y), (x, g.bottom))
        for ch in range(CHANNELS + 1):    # one lane per channel
            y = g.y + ch * self.lane
            pygame.draw.line(screen, GRID, (g.x, y), (g.right, y))
        names = self.lane_names()
        for ch in range(CHANNELS):
            # the signal name(s) first, then small grey "ch0 A5"
            name = " + ".join(SIGNAL_NAMES[s] for s in names[ch]) or UNUSED
            color = WHITE if ch == self.trig_ch and self.edge else (
                GREY if not names[ch] else (200, 200, 120))
            y = g.y + ch * self.lane + 1
            label = win.small.render(name, True, color)
            screen.blit(label, (g.x + 4, y))
            win.text(f"ch{ch} {PINS[ch]}", g.x + 12 + label.get_width(), y, GREY, win.small)
        if self.view is None:
            win.text("Waiting for logic data from the board...", g.x + 250, g.centery)
            self.draw_info()
            return

        screen.set_clip(g.inflate(1, 1))
        first, last = self.offset(), self.offset() + self.span()
        for ch, (line, edges) in enumerate(self.traces):
            self.draw_trace(ch, line, edges, first, last)
        for start, end, signal, text, protocol in self.boxes:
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
        self.draw_info()

    def draw_trace(self, ch, line, edges, first, last):
        """One channel: high = up, low = down, a vertical step at each
        change. Only the changes are drawn, so this is quick."""
        top = self.grid.y + ch * self.lane
        y_of = (top + 0.62 * self.lane, top + 0.28 * self.lane)   # level 0, 1
        start = max(int(first), 0)
        end = min(int(last) + 1, len(line) - 1)
        if start >= len(line) or end <= 0:
            return
        level = line[start]
        points = [(self.x_of(start), y_of[level])]
        for e in edges:                   # (could be a bisect; this is fine)
            if e <= start:
                continue
            if e > end:
                break
            x = self.x_of(e)
            points += [(x, y_of[level]), (x, y_of[line[e]])]
            level = line[e]
        points.append((self.x_of(end), y_of[level]))
        pygame.draw.lines(self.win.screen, TRACE, False, points, 2)

    def draw_box(self, start, end, names, signal, text, protocol):
        """A decoded item: a box under the trace of its signal."""
        ch = self.wiring.get(signal)
        if ch is None:
            return
        win, color = self.win, BOX_COLORS[protocol]
        top = self.grid.y + ch * self.lane + 0.7 * self.lane
        x1, x2 = self.x_of(start), self.x_of(end + 1)
        if start == end:                  # a START/STOP mark: a small flag
            label = win.small.render(text, True, BLACK)
            rect = pygame.Rect(x1 - 1, top, label.get_width() + 6, self.lane * 0.28)
        else:
            label = win.small.render(text, True, color)
            rect = pygame.Rect(x1, top, x2 - x1, self.lane * 0.28)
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
        count = len(self.view["samples"]) if self.view else SAMPLES
        y = self.grid.bottom + 10
        if self.edge == 0:
            status = "free running (no trigger)"
        elif win.trigger_mode == "Single":
            status = ("Single: ARMED, waiting for trigger" if win.single_armed
                      else "Single: STOPPED (S = arm again)")
        elif self.found_trigger:
            status = f"{win.trigger_mode}: triggered"
        else:
            status = f"{win.trigger_mode}: waiting for trigger"
        trig = "" if self.edge == 0 else f"trig ch{self.trig_ch} {EDGES[self.edge]}  "
        win.text(f"{self.nice(self.time_div, 's')}/div  {self.nice(rate, 'S/s')} "
                 f"({self.nice(count / rate, 's')} recorded)  {trig}{status}"
                 f"{'  TEST TRAFFIC' if self.test_on else ''}"
                 f"{'  PAUSED' if win.paused else ''}", self.grid.x, y)
        for i, line in enumerate(self.summary[:2]):
            win.text(line[:118], self.grid.x, y + 22 + 20 * i, BOX_COLORS[
                "UART" if line.startswith("UART") else "I2C" if line.startswith("I2C") else "SPI"])
        if len(self.summary) > 2:         # the third line goes at the very bottom
            win.text(self.summary[2][:118], self.grid.x, win.screen.get_height() - 48,
                     BOX_COLORS["SPI"])

    def draw_wiring_table(self, x, y):
        """The wiring table in the right-hand panel: one row per channel,
        following the I/J assignment. "Board sends it on" is the test
        traffic pin (N) for that signal."""
        win = self.win
        columns = (x, x + 84, x + 182)
        win.text("Wiring (I / J change it)", x, y, WHITE, win.small)
        y += 22
        heads = (("Signal", ""), ("Board sends", "it on"), ("You read", "it on"))
        for col, (top, bottom) in zip(columns, heads):
            win.text(top, col, y, GREY, win.small)
            win.text(bottom, col, y + 16, GREY, win.small)
        y += 35
        pygame.draw.line(win.screen, GRID, (x, y), (x + 280, y))
        names = self.lane_names()
        for ch in range(CHANNELS):
            y += 3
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
