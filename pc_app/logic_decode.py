"""logic_decode.py - turn logic analyzer samples into UART, I2C and SPI text.

Each decoder gets the samples (a bytes object: one byte per sample, bit n =
channel n), the channel number of every signal it needs, and returns a list
of boxes:  (first sample, last sample, signal name, text).
The window draws every box as a small label over the trace of that signal.

The decoders are plain Python on purpose: easy to read and to change.
"""


def levels(samples, ch):
    """The 0/1 level of one channel, for every sample (as a bytes object).
    translate() swaps every byte for its entry in a 256-byte table, so this
    is fast even for many samples."""
    table = bytes((value >> ch) & 1 for value in range(256))
    return bytes(samples).translate(table)


def edges(line):
    """Indexes where a 0/1 list changes (the index of the new level)."""
    return [i for i in range(1, len(line)) if line[i] != line[i - 1]]


def byte_text(value):
    """A byte as text: printable characters as themselves, others as hex."""
    names = {0x0D: "\\r", 0x0A: "\\n", 0x09: "\\t", 0x20: "' '"}
    if value in names:
        return names[value]
    if 0x21 <= value < 0x7F:
        return chr(value)
    return "%02X" % value


# ---------------------------------------------------------------- UART

def decode_uart(samples, rate, ch, baud, name="UART"):
    """UART, 8 data bits, no parity, 1 stop bit (8N1), idle level high.

    A character starts with a falling edge (the start bit). From there we
    know when every bit comes: one bit lasts rate/baud samples. We read each
    bit in its middle, lowest bit first, and the stop bit must be high
    (if not, the baud rate is probably wrong: the box shows '?').
    """
    line = levels(samples, ch)
    per_bit = rate / baud
    boxes = []
    if per_bit < 2:
        return boxes                    # too few samples per bit to decode
    i = 1
    end = len(line)
    while i < end:
        if not (line[i - 1] == 1 and line[i] == 0):
            i += 1
            continue                    # wait for a start bit
        start = i
        middle = lambda bit: int(start + (bit + 0.5) * per_bit)
        if middle(9) >= end:
            break                       # the character is cut off
        if line[middle(0)] != 0:
            i += 1
            continue                    # only a glitch, not a start bit
        value = 0
        for b in range(8):
            value |= line[middle(1 + b)] << b
        good = line[middle(9)] == 1
        text = byte_text(value) if good else "?"
        boxes.append((start, int(start + 10 * per_bit) - 1, name, text))
        i = middle(9)                   # the next start bit comes later
    return boxes


def uart_text(boxes):
    """All decoded UART characters as one string (for the info line)."""
    out = ""
    for _, _, _, t in boxes:
        out += {"\\r": "", "\\n": " | ", "' '": " "}.get(t, t)
    return out


# ---------------------------------------------------------------- I2C

def decode_i2c(samples, scl_ch, sda_ch):
    """I2C: two wires, SCL (clock) and SDA (data), both idle high.

    START: SDA falls while SCL is high.  STOP: SDA rises while SCL is high.
    Between them, SDA changes only while SCL is low, and is read when SCL
    rises. Every 9 clocks make one byte: 8 data bits (highest first) plus
    an answer bit from the other side: 0 = ACK ("got it"), 1 = NACK.
    The first byte after a START is the address (7 bits) + R/W (1 = read).
    """
    scl = levels(samples, scl_ch)
    sda = levels(samples, sda_ch)
    boxes = []
    bits = []                           # (sample, level) since the last byte
    first = False                       # the next byte is an address
    for i in range(1, len(scl)):
        if scl[i] and scl[i - 1]:       # SCL high: look for START / STOP
            if sda[i - 1] and not sda[i]:
                boxes.append((i, i, "SDA", "S"))
                bits, first = [], True
            elif not sda[i - 1] and sda[i]:
                boxes.append((i, i, "SDA", "P"))
                bits = []
        elif scl[i] and not scl[i - 1]:  # SCL rises: read one bit
            bits.append((i, sda[i]))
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

def decode_spi(samples, sck_ch, mosi_ch, miso_ch, cs_ch=None, mode=0):
    """SPI: a clock (SCK), data out (MOSI), data in (MISO), select (CS).

    CS low means "the chip is listening". Each clock edge of the right kind
    moves one bit on BOTH data wires, highest bit first; 8 bits = 1 byte.
    Mode 0 (the most common): SCK idles low, bits are read when SCK rises.
    Modes 1..3 change the idle level and/or the edge.
    Give cs_ch=None if there is no CS wire (then every clock counts).
    """
    sck = levels(samples, sck_ch)
    mosi = levels(samples, mosi_ch) if mosi_ch is not None else None
    miso = levels(samples, miso_ch) if miso_ch is not None else None
    cs = levels(samples, cs_ch) if cs_ch is not None else None
    rising = mode in (0, 3)             # which SCK edge reads the data
    boxes = []
    count, out_v, in_v, start = 0, 0, 0, 0
    for i in range(1, len(sck)):
        if cs is not None and cs[i]:
            count = 0                   # not selected: forget a half byte
            continue
        if cs is not None and not cs[i] and cs[i - 1]:
            boxes.append((i, i, "CS", "start"))
            count = 0
        edge = sck[i] != sck[i - 1] and sck[i] == (1 if rising else 0)
        if not edge:
            continue
        if count == 0:
            start, out_v, in_v = i, 0, 0
        if mosi is not None:
            out_v = out_v << 1 | mosi[i]
        if miso is not None:
            in_v = in_v << 1 | miso[i]
        count += 1
        if count == 8:
            if mosi is not None:
                boxes.append((start, i, "MOSI", "%02X" % out_v))
            if miso is not None:
                boxes.append((start, i, "MISO", "%02X" % in_v))
            count = 0
    return boxes
