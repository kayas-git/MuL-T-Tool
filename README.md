# Function generator + oscilloscope on a NUCLEO-G474RE

A **function generator** is the opposite of an oscilloscope: it does not
measure signals, it **makes** them. This project turns pins **A2** (CH1)
and **D12** (CH2) of a NUCLEO-G474RE into a small **two-channel** function
generator. For each channel the PC chooses the wave (**sine, square,
triangle, sawtooth**, or a **custom** wave you draw with the mouse), the
**frequency** (1 Hz to 10 kHz), the **amplitude** and the **offset** (DC
level), all between 0 and 3.3 V. CH2 can also be **shifted in phase**
against CH1 (for example 90°).

It is a copy of the SCOPE project, so the 2-channel **oscilloscope** and the
**multimeter** are still there. With **two jumper wires, A2 → A0 and
D12 → A1**, you watch the waves you make in the same window.

> ## ⚠️ SAFETY: 0 V to 3.3 V ONLY
> Every input pin goes **straight into the STM32 chip**. There is no
> protection at all. **Never** connect mains (230 V / 110 V), a car battery,
> a 5 V / 9 V / 12 V supply, a phone charger output, or anything negative.
> Doing that can destroy the board **and the USB port of your PC**.
> The generator outputs A2 and D12 only make 0 to 3.3 V. Don't connect
> them to another output, or to anything that has its own supply.

![A 500 Hz triangle wave made by the generator, shown by the scope](docs/screenshot.png)

*(A real screenshot: the generator makes a 500 Hz triangle, 2.5 V peak to
peak around 1.65 V, and CH1 shows it. The green lines at the bottom are the
generator panel; the buttons on the right do the same as the keys. The
board data was read out through the debugger (the serial port was busy at
the time) and drawn by this window, so with the wire A2 → A0 you get the
same picture. [Here is a 300 Hz sawtooth](docs/screenshot_sawtooth.png).)*

```
 PC: "triangle, 500 Hz, 2.5 V, 1.65 V" ──USB──► board fills a table (100 values)
                                                     │
              TIM7 ticks ──► DMA copies the next value ──► DAC1 ──► A2  ──wire──► A0 (scope CH1)
  TIM3 (or TIM7) ticks ──► DMA copies the next value ──► DAC2 ──► D12 ──wire──► A1 (scope CH2)
```

## What it can do

**Function generator** (CH1 on A2, CH2 on D12; each channel has all of
the settings below, and its own **on/off**)
- Waves: **sine, square, triangle, sawtooth, custom** (one period you
  draw with the mouse, see [Draw your own wave](#draw-your-own-wave-d)).
- Frequency: **1 Hz to 10 000 Hz**, in steps of 1 Hz. The board makes the
  closest frequency its timer allows. The window shows that **real**
  frequency next to the one you asked for (see
  [Where the frequency comes from](#where-the-frequency-comes-from)).
- Amplitude (peak to peak) and offset (the middle level): **0 to 3.3 V**,
  in steps of 1 mV. If the wave would go below 0 V or above the supply, it
  is cut flat ("clipped") and the window says **CLIPPED**.
- **CH2 phase** 0 … 359° against CH1, in steps of 3.6°, while CH2 is
  **coupled** to CH1 (same frequency). Uncoupled, CH2 has its own frequency
  (see [Two channels, phase and coupling](#two-channels-phase-and-coupling)).
- Start-up setting: CH1 sine, 1 kHz, 2.0 V peak to peak, offset 1.65 V
  (from 0.65 V to 2.65 V). CH2 the same, but **off** (0 V) and coupled with
  phase 0°.

**Oscilloscope** (A0 and A1) and **multimeter** (volts and Ω on A0,
frequency on D3, continuity on A3): as in SCOPE. 1 kS/s to 2 MS/s,
trigger with Auto / Normal / Single. New: **automatic measurements** for
each channel (Vpp, min, max, average, RMS, frequency) and **cursors** you
drag with the mouse.

**Logic analyzer** (8 digital inputs, PC0 … PC7): records all 8 at once,
10 kS/s to 10 MS/s, 8192 samples, trigger on a rising / falling / any edge
of one channel. The window **decodes UART, I2C and SPI** and writes the
bytes in boxes under the traces. The board can also make **test traffic**
(UART + I2C + SPI) on spare pins, so you can try it with jumper wires only.
See [Logic analyzer](#logic-analyzer-m-m).

## Pins

All of them are on the Arduino-style headers of the Nucleo.

| Nucleo pin | Chip pin | Use |
|------------|----------|-----|
| **A2**     | PA4      | **Generator CH1 output** (DAC1) |
| **D12**    | PA6      | **Generator CH2 output** (DAC2) |
| **A0**     | PA0      | Scope CH1, voltmeter and ohmmeter input |
| **A1**     | PA1      | Scope CH2 |
| **D3**     | PB3      | Frequency / duty cycle input |
| **A3**     | PB0      | Continuity probe (other probe: **GND**) |
| 3V3        | –        | 3.3 V (only for the ohmmeter's known resistor) |
| GND        | –        | Ground (several GND pins on the headers) |
| A5, A4, CN7-35, CN7-37, D1, D0, CN10-4, D9 | PC0 … PC7 | Logic analyzer inputs ch0 … ch7 (see [Logic analyzer](#logic-analyzer-m-m)) |
| D8, D15, D14, D5, D4, D10, D6 | PA9, PB8, PB9, PB4, PB5, PB6, PB10 | Logic analyzer test traffic outputs |

LED LD2 blinks each time a packet goes to the PC: "I'm alive".

## Try it (2 jumper wires)

```
   A2  (generator CH1) ───wire───► A0 (scope CH1)
   D12 (generator CH2) ───wire───► A1 (scope CH2)
```

Then start the PC window (below). Press **G** to change the wave and
**[** / **]** to change the frequency. You see the result on the scope at
once. These keys change CH1; press **Y** to change CH2 instead, and **X**
to switch it on.

Ideas to try:
- **Y**, **X** (CH2 on), **P** `90` **Enter**: two sines a quarter period
  apart, like the screenshot in
  [Two channels, phase and coupling](#two-channels-phase-and-coupling).
- Press **F**, type `440`, **Enter**: the note A. The window says
  "real 439.959 Hz". Why not 440? See the next section.
- Make a square wave from 0 V to 3.3 V (**A** `3.3`, **O** `1.65`) and wire
  A2 (or D12, if that channel makes the square) → **D3**. Press **M**: the
  frequency counter measures your generator.
- Set the offset to 3.0 V with 2 V amplitude: the top is cut off at the
  supply (CLIPPED). A real generator does the same at its limits.

## Where the frequency comes from

The board does not "know" a frequency. It has a **table** with one period of
the wave in it (100 values), and a **timer** (TIM7) that ticks at a fixed
speed. On every tick, the **DMA** copies the next table value into the
**DAC**, and the DAC puts that voltage on A2. After 100 ticks one period is
done, and it starts again. So:

```
   frequency = 170 MHz / (PSC + 1) / (ARR + 1) / 100

   170 MHz = the chip's clock, which also drives TIM7
   PSC + 1 = the timer's "prescaler": it divides the clock first (1..65536)
   ARR + 1 = the timer counts 0, 1, ..., ARR, then ticks: it divides again (1..65536)
   100     = table values in one period
```

PSC and ARR are **whole numbers**, so only some frequencies can be made
exactly. The board picks the closest one.

**Worked example: 440 Hz**
1. Values per second needed: 440 × 100 = 44 000.
2. Timer counts per value: 170 000 000 / 44 000 = **3863.6**. Not a whole
   number, so round it: **3864**.
3. That fits in one timer (up to 65 536), so PSC + 1 = 1 and ARR + 1 = 3864,
   so **PSC = 0, ARR = 3863**.
4. Real frequency: 170 000 000 / 1 / 3864 / 100 = **439.959 Hz**, 0.009 %
   too low. Nobody can hear that.

**Worked example: 1 Hz** (needs a slower timer)
1. Counts per value: 170 000 000 / 100 = **1 700 000**. Too big for ARR
   (at most 65 536), so the prescaler must divide too.
2. Smallest prescaler that fits: 1 700 000 / 65 536 = 25.9 → PSC + 1 = **26**.
3. ARR + 1 = 1 700 000 / 26 = 65 384.6 → **65 385**.
4. Real: 170 000 000 / 26 / 65 385 / 100 = **0.999991 Hz**. The window
   shows exactly this, with PSC + 1 = 26 and ARR + 1 = 65 385.

**Higher frequency, bigger rounding.** At 7000 Hz the timer counts only
242.86 per value. That rounds to 243 → **6995.9 Hz** (−0.06 %). The fewer the
counts, the bigger one count is. At 10 000 Hz it is 170 counts, exactly.

**Why at most 10 kHz?** At 10 kHz the DAC gets 10 000 × 100 = **1 000 000
values a second**, the most this DAC (with its output buffer) is made for.
Faster would need fewer table values, so the waves would look like stairs.
We keep it simple: always 100 values, and the timer changes speed.

## 1. Build and flash the board (STM32CubeIDE)

1. *File → Import… → General → Existing Projects into Workspace → Next*.
2. *Select root directory*: `...\STM Projects\FUNCGEN\FuncGen`. Tick
   **FuncGen**, then *Finish*. (It has its own name, so it can sit in the same
   workspace as **Scope**.)
3. Build with the hammer button. You should get 0 errors and 0 warnings.
4. Plug in the Nucleo, then *Run → Run* (the green play button). When it
   asks, choose *STM32 C/C++ Application* and *OK*.

There is only one board, so flashing FuncGen replaces Scope on it (and back
again). FuncGen can do everything Scope can.

To change pins or timers, open `FuncGen.ioc` (CubeMX), edit, save and let it
generate code. Our own code is in `generator.c`, `scope.c` and the
`USER CODE` sections of `main.c`, so it is kept.

## 2. Run the PC window

```
cd pc_app
py -m pip install -r requirements.txt
py funcgen_window.py
```

It finds the board's COM port by itself. If not, use
`py funcgen_window.py --port COM4` (Device Manager → *Ports* shows the
"STMicroelectronics STLink Virtual COM Port").

Close the window before flashing the board again. Only one program can use
the COM port at a time.

## Controls

**Buttons or keys, your choice.** Every key below also has a button in
the panel on the right of the window, grouped as Mode, Scope, Trigger,
View and Generator. Each button says what it does, with its key in grey on
the right (for example `Wave sine   G`). Click it with the mouse and the
window does exactly what the key does. Toggle buttons show the current
state ("Mode: Auto", "Edge: rising", "CH2 shown", "Edit CH2", "Output ON",
"CH2 coupled"). While you draw a wave the panel shows only **Send it /
Flat line / Cancel**, and while you type a value it shows **OK / Cancel /
Delete digit** (type the digits on the keyboard). Esc on the keyboard
still quits the window; the Cancel button never does.

**Generator** (the green lines under the scope show both channels; `< Y`
marks the one the keys change)

| Key | Does |
|-----|------|
| **Y** | Choose the channel the generator keys change: CH1 (A2) ↔ CH2 (D12) |
| **X** | That channel's output on / off (off = 0 V) |
| **G** | Next wave: sine → square → triangle → sawtooth → custom → sine |
| **D** | Draw your own wave with the mouse (see below) |
| **[** / **]** | Frequency down / up in 1-2-5 steps (1, 2, 5, 10, 20, 50, ... 10 000 Hz) |
| **F** | Type a frequency in Hz, then **Enter** (1 to 10 000) |
| **A** | Type the amplitude in volts peak to peak, then **Enter** (0 to 3.3) |
| **O** | Type the offset (middle level) in volts, then **Enter** (0 to 3.3) |
| **P** | Type CH2's phase in degrees, then **Enter** (0 to 359) |
| **L** | CH2 coupled to CH1 (same frequency, phase works) or not (own frequency) |
| **R** | Align: restart both channels together |
| Esc | While typing: cancel. Backspace deletes a digit |

Out-of-range numbers are set to the nearest limit. Under the screen, one
line per channel:

```
GEN CH1 (A2) ON  triangle  500 Hz  2.50 Vpp  offset 1.65 V
GEN CH2 (D12) ON  sine  coupled  phase 90°  2.00 Vpp  offset 1.65 V  < Y
```

While CH2 is coupled, its frequency is CH1's, so its line shows the phase
instead. The board can only make some frequencies exactly (see the formula
above); when the real one differs by more than 0.05 % it is added in
brackets, e.g. `7000 Hz (real 6995.88 Hz)`. The same goes for a phase that
is not a multiple of 3.6°: `phase 45° (real 46.8°)`.

A new setting is used at the start of the board's next capture. At slow
time/div (50 ms/div) that can take up to a second.

### Two channels, phase and coupling

![CH1 and CH2: 1 kHz sines, CH2 90° ahead](docs/screenshot_dual.png)

*(Real data from the board: both channels make a 1 kHz sine, 2 Vpp around
1.65 V, with CH2 (cyan) set to 90°. CH2 reaches its top a quarter period
(0.25 ms) **before** CH1 (yellow): it is 90° **ahead**. Wires A2 → A0 and
D12 → A1. The samples were read out of the board through the debugger,
because another program had the COM port, and drawn by this window.)*

Each channel has its own wave, frequency, amplitude, offset, on/off and
custom drawing. **Y** chooses which one the generator keys change.

**Coupled** (the default, **L** switches): CH2 uses CH1's timer, so it
always has exactly CH1's frequency (its own frequency setting is kept for
later, but not used). Now **P** can shift CH2: its table simply starts
somewhere else. With 90°, CH2 starts at point 25 of its 100 (90 / 360 × 100
= 25). One point = 360° / 100 = **3.6°**, so the phase is rounded to the
nearest 3.6° (45° becomes 46.8°; the window shows "(real 46.8°)"). This is
how real two-channel generators work too.

**Not coupled**: CH2 has its own timer and frequency. Two different
frequencies keep sliding past each other, so a phase means nothing: the
window shows CH2's own frequency instead. Even two "equal" frequencies drift a little.

**R** (align) restarts both channels at the same moment. Any change to
either channel does that too, so CH1 hiccups briefly when you change CH2.

Phase measured on this board (CH1 and CH2 1 kHz sines, coupled; phase
from fitting a sine to 1000 samples of each channel):

| Set | Board makes | Measured |
|----:|------------:|---------:|
| 0° | 0.0° | 0.0° |
| 45° | 46.8° | 46.8° |
| 90° | 90.0° | 90.0° |
| 180° | 180.0° | 180.0° |
| 270° | 270.0° | 270.0° |

### Draw your own wave (D)

![Drawing mode](docs/screenshot_draw.png)

1. Press **D**. The scope picture is replaced by a drawing area that starts
   with the current custom wave (at first: 4 stairs).
2. Hold the **left mouse button** and draw **one period**, from left to
   right. You can go over parts again. **C** starts from a flat line.
3. Press **Enter**: the window turns your drawing into 100 points, sends
   them to the board, and switches the generator to **custom**. (This is for
   the channel chosen with **Y**; each channel keeps its own drawing.)
   **Esc** cancels and keeps the old wave.

**Amplitude and offset still work** on a drawn wave: the top of the
drawing area is `offset + amplitude / 2`, the bottom is
`offset − amplitude / 2` (the labels "top = ..." and "bottom = ..." show
the values). So you can draw once and then make it bigger, smaller or
higher with **A** and **O**, and faster with **[ ]** / **F**, just like the
other waves. For the full 0 … 3.3 V use amplitude 3.3 and offset 1.65.

![A drawn "heartbeat" at 200 Hz, with the cursors on](docs/screenshot_custom.png)

*(Real screenshot of a drawn "heartbeat", 200 Hz, 3.0 Vpp. Cursors t1/t2
measure one period: dt = 5 ms, 1/dt = 200 Hz. V1/V2 sit on the bottom and
the top: dV = 2.67 V. Board data read through the debugger, like the first
screenshot.)*

### Cursors and automatic measurements

Under the scope, one line per channel is measured from the samples
on screen:

```
CH1: Vpp 2.67  min 0.37  max 3.04  avg 1.166  rms 1.213 V  f 200 Hz (T 5 ms)
```

- **Vpp** = max − min. **avg** = the average (the DC level).
- **rms** = √(average of v²). It **includes** the DC level, so a 2 Vpp sine
  around 1.65 V gives about 1.80 V, not 0.71 V.
- **f** counts how often the signal goes up through its middle. It needs at
  least 2 periods on screen; otherwise it shows "-".

Press **K** to show the **cursors**: two vertical lines **t1 / t2** and two
horizontal lines **V1 / V2**. Drag any of them with the left mouse button.
The box at the top left shows **dt** (time between t1 and t2), **1/dt**
(the frequency, if dt is one period) and **dV** = V2 − V1.

Press **K** again for **track** mode, like on a real scope: you drag only
t1 / t2, and V1 / V2 jump by themselves to the wave's voltage at t1 and t2
(a small ring marks each point). They follow the wave as it changes. Track
uses the trigger channel; **T** switches between CH1 and CH2. The box shows
"MANUAL" or "TRACK on CH1". A third **K** hides the cursors.

**Max / min between the cursors:** while the cursors are on (manual or
track), the window also searches the trigger channel **between t1 and t2**
for its highest and lowest sample. A small ▼ marks the max and a ▲ the
min. The box adds "max 2.650 V @ t +400 us" (time after the left-hand
cursor), the same for min, and "max − min". Move t1 / t2 around one bump
to measure just that bump.

![Track mode with max/min markers on a 1 kHz triangle](docs/screenshot_track.png)

*(Track mode on a real 1 kHz triangle from the board: V1 / V2 are the
wave's voltage at t1 / t2, and ▼ / ▲ mark the max and min between them.)*

**Scope and meter** (same as SCOPE)

| Key | Does |
|-----|------|
| **M** | Switch: oscilloscope → multimeter → logic analyzer → oscilloscope |
| ← / → | Time/div: faster / slower |
| ↑ / ↓ | Volts/div: zoom in / out |
| PgUp / PgDn | Trigger level ±0.1 V |
| E | Trigger on rising or falling edge |
| T | Trigger on CH1 or CH2 |
| Tab | Trigger mode: Auto → Normal → Single |
| S | Arm a Single capture (again) |
| C | Clear the screen |
| 1 / 2 | Show / hide CH1 / CH2 |
| **K** | Cursors: off → manual (drag all 4 lines) → track (V1/V2 follow the wave) → off |
| Space | Pause |
| F12 | Save `screenshot.png` |
| Esc | Quit |

Tip: for a nice picture, choose a time/div that shows 2 to 5 periods. For
1 kHz that is 0.5 or 1 ms/div. Trigger level 1.6 V works with the default
offset of 1.65 V.

## Logic analyzer (M, M)

A logic analyzer is like a scope for **digital** signals: it only asks
"0 or 1?" on 8 wires at once, very fast, and can then read the bytes that
travel on a bus (UART, I2C, SPI). Press **M** twice (scope → meter →
logic). The scope, meter and both generator channels keep working.

![Decoded UART: "Hello Mul-T 3", with the data table (V) under the traces](docs/screenshot_logic_uart.png)

Each channel has its own colour (ch0 light grey, ch1 brown, ch2 pink, ch3
orange, ch4 yellow, ch5 green, ch6 blue, ch7 purple), used for its trace
and its name. Each trace is named after the signal it carries ("UART TX", "I2C SCL",
…, small grey "ch0 A5" after it, and "trig" on the trigger channel). A channel with no signal on it says
"(unused)". In the right-hand panel, the **wiring table** shows, for each
channel, the signal, the pin the board's test traffic sends it on and the
pin you read it on. Both follow **I / J**: put a signal on another
channel and the names and the table move with it.

### Inputs

| Channel | Nucleo pin | Chip pin |
|---------|------------|----------|
| ch0 | **A5** | PC0 |
| ch1 | **A4** | PC1 |
| ch2 | **CN7-35** (left morpho header) | PC2 |
| ch3 | **CN7-37** (left morpho header) | PC3 |
| ch4 | **D1** | PC4 |
| ch5 | **D0** | PC5 |
| ch6 | **CN10-4** (right morpho header) | PC6 |
| ch7 | **D9** | PC7 |

0 V = 0, 3.3 V = 1. **Only 0 … 3.3 V!** An unconnected input reads 0
(a weak pull-down inside the chip). Connect the GND of the thing you
measure to the Nucleo's GND.

Note: D0/D1 are also the pins of the ST-LINK's serial port on some Nucleo
boards. On the G474RE they are free (the PC link uses PA2/PA3), so they
are fine as inputs.

### Test traffic (N): try it with 7 jumper wires

Press **N**: every 10 ms the board sends, on spare pins,
- **UART** 115200 baud 8N1: `Hello Mul-T 0` … `Hello Mul-T 9` + CR LF,
- **I2C** at 250 kHz: write `10` to address `42`, then read one byte
  (`5A`) from it,
- **SPI** mode 0 at 500 kHz: MOSI `9F 00 00 00` (a "read ID" command),
  MISO answers `FF EF 40 18`.

All three start together, so a trigger on one of them shows the others too.

| Wire from (test output) | Signal | to (input) | Pin name |
|-------------------------|--------|------------|----------|
| **D8**  (PA9)  | UART TX | **A5** | ch0 |
| **D15** (PB8)  | I2C SCL | **A4** | ch1 |
| **D14** (PB9)  | I2C SDA | **D9** | ch7 |
| **D5**  (PB4)  | SPI SCK | **D1** | ch4 |
| **D4**  (PB5)  | SPI MOSI | **D0** | ch5 |
| **D10** (PB6)  | SPI MISO | **CN7-35** | ch2 |
| **D6**  (PB10) | SPI CS | **CN7-37** | ch3 |

This is the window's starting channel assignment, so it decodes at once.
(The test I2C has no pull-up resistors: the board drives both levels. A
real I2C bus needs pull-ups, e.g. 4.7 kΩ to 3.3 V.)

Then:
1. **N** (test traffic on). The default trigger is a falling edge on ch0 =
   the UART start bit.
2. **→** to 200 µs/div (the window starts at 1 MS/s): the whole "Hello" line.
3. **T** until "Trigger ch7" (SDA), **PgUp** to 10 MS/s, **←** to 20 µs/div:
   the I2C transfer. **.** moves later in time: the SPI transfer.

![Decoded I2C (and the start of SPI), measuring SCL (U)](docs/screenshot_logic_i2c.png)

![Decoded SPI: CS, SCK, MOSI, MISO, measuring SCK (U)](docs/screenshot_logic_spi.png)

![The data table (V) with I2C and SPI rows; the clicked row is framed](docs/screenshot_logic_table.png)

*(Real data: the board's test traffic, recorded by the board at 500 kS/s
(UART) and 2 MS/s (I2C, SPI) with the generator running, read out over
the debugger and drawn by the window's own code. These recordings were
4096 samples long, half of a normal one, so "recorded" shows half the
usual time. UART was recorded separately from I2C/SPI.)*

### Zoom, pan, data table and measurements

Like on a PC logic analyzer program:

- **Mouse wheel** over the traces zooms in / out **around the mouse
  pointer** (the moment under the pointer stays put). **Drag** with the
  left button to slide through the recording. With the cursors on (K),
  grabbing a cursor line moves that cursor; dragging anywhere else still
  slides the picture. ← / → and , / . still work.
- **V** (button "Data table") shows every decoded item in a list under the
  traces (the traces get a bit shorter). Each row has a **time** (from the
  trigger, or from the start of the recording if there is no trigger) and:

  | Column | UART | I2C | SPI |
  |--------|------|-----|-----|
  | Event | byte | start, address, data, stop | CS low, byte |
  | Value (hex) | the byte | the address / data byte | `MOSI 9F  MISO FF` |
  | Info | the character, e.g. `'H'` | read/write, ACK/NACK | |

  Scroll with the mouse wheel over the table or **↑ / ↓**. **Click a row**
  and the view jumps to it (the row gets a frame).
- **W** (button "Export CSV") saves the list as a CSV file (Excel,
  LibreOffice, any text editor) in `pc_app/captures/`, named after the
  date and time, e.g. `logic_20260115_143012.csv`. The window shows the
  file name for a few seconds. Columns: time in seconds, sample number,
  protocol, event, value (hex), info. Tip: **Space** (pause) or **S**
  (single) first, so the list doesn't change while you look at it.
- **U** (button "Measure") picks a channel to measure: ch0 → … → ch7 →
  off. The line under the traces shows its frequency, period, duty cycle,
  high and low time and the number of edges in the recording. The times
  are the *typical* (median) values over the whole recording, so one
  long gap (e.g. between two I2C transfers) doesn't spoil them. "-" means
  there are not enough edges to tell (a steady line, or only 1 or 2 edges).

### Time ruler and hover pop-up

- **Time ruler.** The vertical grid lines (dashed) are glued to *time*, not to the
  screen: when you zoom or drag they move with the traces. Solid lines
  separate the channels. Traces are thin 1-pixel lines. There is one
  line per division (1-2-5 steps, e.g. every 2 µs or 5 ms), with small
  ticks in between. The label on top of each line is the time **from the
  trigger** (white **0**), negative before it, e.g. `-10 us  0  +10 us`.
  Without a trigger, 0 is the start of the recording.
- **Hover pop-up.** Hold the mouse still over a trace (no button pressed).
  For the pulse under the pointer (dark grey arrows):
  - an arrow **above** the trace shows the **width** of that pulse
    (from the edge before the pointer to the edge after it),
  - an arrow **below** shows the **period** (to the next edge going the
    same way),
  - a small box shows the signal name, width (high or low), period,
    frequency (1 / period) and duty cycle (high time / period).

  "-" means it can't be measured there: a steady line, or a pulse cut off
  by the start or end of the recording. The pop-up hides while you drag.

![Hovering over SPI SCK: 1 µs high pulse, 2 µs period, 500 kHz, 50 %; the time ruler on top](docs/screenshot_logic_hover.png)

### Showing fewer channels (Digital boxes, Fit rows)

At the top of the panel, under **Digital**, there is one small box per
channel, 0 … 7, in that channel's colour. A filled box = the channel is
shown, an empty outline = hidden. Click a box (or press its number key
0 … 7) to show or hide that channel; the lanes below it move up. **All**
(Home) shows every channel, **Clear** (End) hides them all. A hidden
channel is still recorded and decoded: its bytes stay in the decoded text
and in the data table, only its lane is gone.

**Fit rows** (Z) makes the shown lanes share the whole trace area, so with
only 2 channels on, each one is 4 times as tall. With Fit rows off, every
lane keeps its normal height and the space under the last one stays empty.
In every lane the trace uses the whole height: high is just under the
channel name and low just above the strip for the decoded boxes, so a
big lane gives a big, easy-to-read trace.

![Only I2C SCL and SDA shown (boxes 1 and 7), Fit rows on: two big lanes](docs/screenshot_logic_fit.png)

### Timer mode (H): record for a number of seconds

A normal capture is short (8192 samples). In **timer mode** the board
records **without stopping** for as long as you ask, then the window shows
the whole recording; zoom, drag, decode, the data table, CSV and the hover
pop-up all work on it, like on a normal capture.

1. Choose the sample rate first (**PgUp / PgDn**, at most **5 MS/s** in
   timer mode).
2. Press **H** (or the "Timer record" button), type the seconds (for example
   `2.5`, up to **60 s**) and press Enter.
3. The screen shows "Recording... 1.2 s of 2.5 s". **H** again stops early and shows
   what was recorded so far.
4. **C** (clear) or **Tab / S** go back to the normal, live captures, with
   the time/div you had before the recording and time 0 (the trigger) in
   view again. Changing a live setting (PgUp / PgDn, E, T, N) or leaving
   logic mode (M) does the same.

![A 1.5 s timer recording of the test traffic at 2 MS/s: one burst every 10 ms](docs/screenshot_logic_timer.png)

The board doesn't send every sample (1 MS/s for 10 s would be 10 million
bytes, far too much for the USB link). It sends only **how long the
inputs stayed the same** ("0x5F for 1234 samples, then 0x5D for 3
samples, …"). That is small as long as the signals don't change too often.
If they change too often for the link, the board can't keep up and the
window says **"OVERFLOW: too many edges … lower the sample rate"** and
shows only the part before the data was lost; it never shows wrong data.
The test traffic records fine at 1 MS/s and 2 MS/s, and at 5 MS/s for a
few seconds.

### Keys in logic mode

| Key | Does |
|-----|------|
| ← / → | Time/div: zoom in / out |
| , / . | Move earlier / later in the recording |
| PgUp / PgDn | Sample rate up / down (10 kS/s … 10 MS/s, starts at 1 MS/s) |
| E | Trigger edge: none → rising → falling → any |
| T | Trigger channel ch0 … ch7 |
| Tab / S | Trigger mode Auto / Normal / Single; arm Single |
| H | Timer mode: type the seconds to record (up to 60 s); while recording: stop |
| I | Choose a signal: UART TX, I2C SCL, I2C SDA, SPI SCK, SPI MOSI, SPI MISO, SPI CS |
| J | Put that signal on ch0 … ch7, or "off" |
| B | UART baud rate (9600 … 921600) |
| N | Test traffic on / off |
| K | Two time cursors (drag them): Δt, 1/Δt, time from the trigger |
| Mouse wheel / drag | Zoom around the pointer / slide through the recording |
| Mouse over a trace | Pop-up: pulse width, period, frequency, duty |
| V | Data table of the decoded items on / off |
| ↑ / ↓ (or wheel over the table) | Scroll the data table; click a row = go there |
| W | Save the data table as a CSV file in `pc_app/captures/` |
| U | Measure a channel: ch0 … ch7, off |
| 0 … 7 (or click a Digital box) | Show / hide that channel |
| Home / End | Digital **All** (show every channel) / **Clear** (hide them all) |
| Z | Fit rows: the shown lanes fill the whole height |
| C | Clear the screen |
| Space, F12, M | Pause, screenshot, next mode |

The generator keys (G, [, ], F, A, O, Y, X, …) work in logic mode too.
Their buttons and the generator status lines are hidden here, to make
room for the wiring table and the decoded text; M back to the scope shows
them again.

What to choose:
- The sample rate should be **at least 4×** the fastest signal (UART: 4 ×
  baud; the window warns if it's too low). 10 MS/s is enough for SPI up to
  about 2 MHz and fast I2C (400 kHz).
- One recording is 8192 samples: 0.8 ms at 10 MS/s, 82 ms at 100 kS/s.
  Longer: timer mode (H).
- SPI is decoded as mode 0 (read on the rising SCK edge), most significant
  bit first. CS is optional (unassigned = every 8 clocks are a byte).

## Measured on this board

The board's own ADC measured the generator (test build: A2 read inside the
chip, 1000 samples, the time between crossings of the middle level).

| Setting | Formula says | Measured | Difference |
|---------|-------------:|---------:|-----------:|
| sine 1 kHz | 1000.000 Hz | 1000.001 Hz | +1 ppm |
| sine 440 Hz | 439.959 Hz | 439.960 Hz | +3 ppm |
| triangle 7 kHz | 6995.885 Hz | 6996.49 Hz | +86 ppm |
| square 3 kHz | 2998.236 Hz | 2998.78 Hz | +180 ppm |
| sawtooth 10 kHz | 10 000.000 Hz | 10 000.03 Hz | +3 ppm |
| sine 50 Hz | 50.0000 Hz | 50.0000 Hz | −1 ppm |
| sine 5 Hz | 5.0000 Hz | 5.0014 Hz | +294 ppm |

(1 ppm = 0.0001 %.) The small differences come from the **measurement**
(only a few periods fit in one capture), not from the generator: the
generator is exactly the formula. The **real** frequency is "formula ± the
error of the chip's clock". The clock is the chip's internal oscillator,
±1 % at most, often much better. The scope uses the same clock, so it cannot
see that error. You'd need a better instrument for that.

| Voltage test | Measured |
|--------------|----------|
| 2.0 Vpp around 1.65 V (sine/triangle/square) | 0.647 to 2.650 V |
| 3.3 Vpp around 1.65 V (full range) | 0.038 to 3.272 V (VDDA = 3.272 V) |
| square 0.5 Vpp around 0.25 V | 0.038 to 0.501 V (the DAC's "0 V" comes out as about 0.04 V) |
| sine 1 Vpp around 3.0 V | 2.498 to 3.272 V (the top is clipped at the supply) |

So the output really goes from about **0.04 V to the supply (3.27 V)**.
The "3.3 V" is really the board's supply, about 3.27 V from USB; the board
measures it at start-up and scales the table to it.

## Limits (it's a learning tool, not a real instrument)

- 1 Hz to 10 kHz, 0 to 3.3 V, no negative voltages.
- Always 100 values per period: a 10 kHz sine is 100 small steps. Fine for
  the scope; a real generator would add a filter to smooth them.
- The output can't drive much current. Connect it to inputs (like A0), not
  to a speaker or an LED without a resistor of at least 1 kΩ.
- The output reaches about 0.04 V at the bottom, not exactly 0 V.
- When you change a setting, both channels stop for a moment and restart
  at the beginning of their tables (that keeps the phase right).
- CH2's phase only works while it is coupled to CH1, in steps of 3.6°.
- Frequency accuracy: the formula is exact; the chip's clock is ±1 %.
- A drawn wave has 100 points with 256 levels each (0 … 255). Sharp jumps
  in a drawing are fine, but a fast mouse can't draw finer detail than
  1/100 of a period.
- The board forgets a drawn wave when it is reset (it starts with the
  4 stairs). The window notices and sends its drawing again when you
  choose "custom".
- Logic analyzer: the board records 8192 samples, then sends them (about
  20 ms), then records again. Something that happens while it sends is
  missed. The trigger is looked for **after** recording, so a capture
  without the edge shows "waiting for trigger" (Normal) or is shown anyway
  (Auto). Timer mode (H) records without gaps, up to 60 s at up to
  5 MS/s, as long as the signals don't change too often for the link.
- Logic inputs are 0 … 3.3 V only. No level shifting for 5 V logic.

## Files

```
FUNCGEN/
├── README.md                     this file
├── HOW_IT_WORKS.md               the code, explained step by step
├── docs/screenshot.png           triangle on the scope (screenshot_sawtooth.png: sawtooth,
│                                 screenshot_draw.png / screenshot_custom.png: a drawn wave,
│                                 screenshot_dual.png: CH1 and CH2 90° apart,
│                                 screenshot_logic_uart/i2c/spi/table/hover/fit/timer.png: logic analyzer)
├── pc_app/
│   ├── funcgen_window.py         the PC window (pygame): scope, meter, cursors, generator panel, drawing
│   ├── logic_view.py             the logic analyzer screen: traces, zoom/pan, cursors, data table, CSV, measurements, keys
│   ├── logic_decode.py           UART, I2C and SPI decoders
│   ├── requirements.txt
│   └── captures/                 CSV files saved with W in logic mode (not in git)
└── FuncGen/                      STM32CubeIDE project
    ├── FuncGen.ioc               CubeMX settings (pins, ADCs, DACs, timers, DMA, UART)
    └── Core/
        ├── Src/main.c            generated; our lines are in USER CODE
        ├── Src/generator.c       NEW: 2 channels: table -> DMA -> DAC, timer maths, phase
        ├── Inc/generator.h       NEW: wave names and limits
        ├── Src/scope.c           capture + measure + send; receives 'G', 'W', 'P' and 'L' commands
        ├── Inc/scope.h
        ├── Src/logic.c           NEW: logic analyzer: TIM4 + DMA copy GPIOC's inputs, trigger search
        ├── Inc/logic.h
        ├── Src/testtraffic.c     NEW: test UART (USART1) + I2C/SPI played by TIM16 + DMA
        └── Inc/testtraffic.h
```
