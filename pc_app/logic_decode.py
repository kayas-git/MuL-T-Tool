"""logic_decode.py - turn logic analyzer recordings into UART, I2C and SPI text.

A recording is kept as one Trace per channel (see below): the level at the
start plus the list of samples where the level changes ("edges"). This is
small and fast even for a long timer-mode recording of millions of samples,
because digital signals change only now and then.

Each decoder gets the Traces of the signals it needs and returns a list of
boxes:  (first sample, last sample, signal name, text).
The window draws every box as a small label over the trace of that signal.

The decoders are plain Python on purpose: easy to read and to change.
"""
import array
import bisect
import heapq


def levels(samples, ch):
    """The 0/1 level of one channel, for every sample (as a bytes object).
    translate() swaps every byte for its entry in a 256-byte table, so this
    is fast even for many samples."""
    table = bytes((value >> ch) & 1 for value in range(256))
    return bytes(samples).translate(table)


def edges(line):
    """Indexes where a 0/1 list changes (the index of the new level)."""
    return [i for i in range(1, len(line)) if line[i] != line[i - 1]]


class Trace:
    """One channel of a recording, stored as its edges:
        first  the level (0 or 1) of sample 0
        edges  the samples where the level changes, in order (sample e
               already has the new level)
        n      how many samples the recording has
    Sample i is at level `first`, flipped once for every edge up to i."""

    def __init__(self, first, edges, n):
        self.first, self.edges, self.n = first, edges, n

    def __len__(self):
        return self.n

    def at(self, i):
        """The level (0 or 1) of sample i. bisect finds how many edges
        come at or before i in a few steps, even in a list of millions."""
        return self.first ^ (bisect.bisect_right(self.edges, i) & 1)

    def after(self, k):
        """The level just after edge number k (0 = the first edge)."""
        return self.first ^ ((k + 1) & 1)


def trace(samples, ch):
    """The Trace of channel ch of a normal capture (one byte per sample)."""
    line = levels(samples, ch)
    first = line[0] if line else 0
    return Trace(first, array.array("q", edges(line)), len(line))


def byte_text(value):
    """A byte as text: printable characters as themselves, others as hex."""
    names = {0x0D: "\\r", 0x0A: "\\n", 0x09: "\\t", 0x20: "' '"}
    if value in names:
        return names[value]
    if 0x21 <= value < 0x7F:
        return chr(value)
    return "%02X" % value


def byte_value(text):
    """The opposite of byte_text: the text of a UART box back to a byte."""
    names = {"\\r": 0x0D, "\\n": 0x0A, "\\t": 0x09, "' '": 0x20}
    if text in names:
        return names[text]
    if len(text) == 1:
        return ord(text)
    return int(text, 16)


def ascii_text(value):
    """A byte as a character for the data table: 'A', \\n, or '' if it
    is not a printable character."""
    if value in (0x0D, 0x0A, 0x09):
        return byte_text(value)
    return f"'{chr(value)}'" if 0x20 <= value < 0x7F else ""


# ---------------------------------------------------------------- UART

def decode_uart(line, rate, baud, name="UART"):
    """UART, 8 data bits, no parity, 1 stop bit (8N1), idle level high.

    A character starts with a falling edge (the start bit). From there we
    know when every bit comes: one bit lasts rate/baud samples. We read each
    bit in its middle, lowest bit first, and the stop bit must be high
    (if not, the baud rate is probably wrong: the box shows '?').
    """
    per_bit = rate / baud
    boxes = []
    if per_bit < 2:
        return boxes                    # too few samples per bit to decode
    free = 0                            # the next start bit comes at/after this
    for k, start in enumerate(line.edges):
        if start < free or line.after(k) != 0:
            continue                    # inside a character, or a rising edge
        middle = lambda bit: int(start + (bit + 0.5) * per_bit)
        if middle(9) >= len(line):
            break                       # the character is cut off
        if line.at(middle(0)) != 0:
            continue                    # only a glitch, not a start bit
        value = 0
        for b in range(8):
            value |= line.at(middle(1 + b)) << b
        good = line.at(middle(9)) == 1
        text = byte_text(value) if good else "?"
        boxes.append((start, int(start + 10 * per_bit) - 1, name, text))
        free = middle(9)                # the next start bit comes later
    return boxes


def uart_text(boxes):
    """All decoded UART characters as one string (for the info line)."""
    out = ""
    for _, _, _, t in boxes:
        out += {"\\r": "", "\\n": " | ", "' '": " "}.get(t, t)
    return out


# ---------------------------------------------------------------- I2C

def decode_i2c(scl, sda):
    """I2C: two wires, SCL (clock) and SDA (data), both idle high.

    START: SDA falls while SCL is high.  STOP: SDA rises while SCL is high.
    Between them, SDA changes only while SCL is low, and is read when SCL
    rises. Every 9 clocks make one byte: 8 data bits (highest first) plus
    an answer bit from the other side: 0 = ACK ("got it"), 1 = NACK.
    The first byte after a START is the address (7 bits) + R/W (1 = read).

    Only the moments where one of the wires changes matter, so we walk
    through the edges of both wires together, in time order.
    """
    boxes = []
    bits = []                           # (sample, level) since the last byte
    first = False                       # the next byte is an address
    events = heapq.merge(((e, "SCL") for e in scl.edges),
                         ((e, "SDA") for e in sda.edges))
    for i, wire in events:
        if wire == "SDA":
            if scl.at(i) and scl.at(i - 1):   # SDA changes while SCL is high
                if not sda.at(i):
                    boxes.append((i, i, "SDA", "S"))
                    bits, first = [], True
                else:
                    boxes.append((i, i, "SDA", "P"))
                    bits = []
        elif scl.at(i):                 # SCL rises: read one bit
            bits.append((i, sda.at(i)))
            if len(bits) == 9:
                value = 0
                for _, b in bits[:8]:
                    value = value << 1 | b
                ack = "ACK" if bits[8][1] == 0 else "NACK"
                if first:
                    rw = "R" if value & 1 else "W"
                    text = "addr %02X %s %s" % (value >> 1, rw, ack)
                else:
                    text = "%02X %s" % (value, ack)
                boxes.append((bits[0][0], i, "SDA", text))
                bits, first = [], False
    return boxes


# ---------------------------------------------------------------- SPI

def decode_spi(sck, mosi, miso, cs=None, mode=0):
    """SPI: a clock (SCK), data out (MOSI), data in (MISO), select (CS).

    CS low means "the chip is listening". Each clock edge of the right kind
    moves one bit on BOTH data wires, highest bit first; 8 bits = 1 byte.
    Mode 0 (the most common): SCK idles low, bits are read when SCK rises.
    Modes 1..3 change the idle level and/or the edge.
    Give None for a wire that is not connected (no CS: every clock counts).
    Like I2C, we walk through the edges of CS and SCK in time order.
    """
    reading = 1 if mode in (0, 3) else 0   # the SCK level after a reading edge
    boxes = []
    count, out_v, in_v, start = 0, 0, 0, 0
    cs_edges = cs.edges if cs is not None else []
    # (CS first when both change at the same sample: "CS" < "SCK")
    events = heapq.merge(((e, "CS") for e in cs_edges),
                         ((e, "SCK") for e in sck.edges))
    for i, wire in events:
        if wire == "CS":
            count = 0                   # a new start (or the end): forget a half byte
            if not cs.at(i):
                boxes.append((i, i, "CS", "start"))
            continue
        if cs is not None and cs.at(i):
            continue                    # not selected
        if sck.at(i) != reading:
            continue                    # the other clock edge
        if count == 0:
            start, out_v, in_v = i, 0, 0
        if mosi is not None:
            out_v = out_v << 1 | mosi.at(i)
        if miso is not None:
            in_v = in_v << 1 | miso.at(i)
        count += 1
        if count == 8:
            if mosi is not None:
                boxes.append((start, i, "MOSI", "%02X" % out_v))
            if miso is not None:
                boxes.append((start, i, "MISO", "%02X" % in_v))
            count = 0
    return boxes