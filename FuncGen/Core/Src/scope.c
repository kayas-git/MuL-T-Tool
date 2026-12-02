/* scope.c - measure, then send everything to the PC. Over and over.
 *
 * One round of scope_run():
 *   1. capture SAMPLES values on A0 (ADC1) and A1 (ADC2) at the same time,
 *      paced by TIM6 (the sample rate),
 *   2. measure the chip's supply voltage with ADC5 and the built-in
 *      reference (this makes the voltages accurate),
 *   3. read the frequency counter (TIM2) and the continuity pin,
 *   4. send one packet to the PC (it includes the generator's settings).
 * The PC window does the rest (trigger, drawing, multimeter numbers).
 *
 * The PC sends us four kinds of messages:
 *   - one byte 0..10: the new sample rate (an index into RATES[] below),
 *   - 'G' + 12 bytes: new settings for one generator channel,
 *   - 'W' + 102 bytes: a new custom wave shape for one channel,
 *   - 'P' + 4 bytes: channel 2's phase and coupling,
 *   - 'L' + 6 bytes: logic analyzer settings (logic.c) and test traffic,
 *   - 'R' + 5 bytes: timer mode, record the logic inputs for a while.
 * See HAL_UART_RxCpltCallback. Every "letter" message ends with a check
 * byte, so adding another one later is easy.
 *
 * In logic analyzer mode step 1 records the 8 logic inputs instead
 * (logic.c) and step 4 sends a "logic packet" (see send_logic_packet).
 * After an 'R' message the board records for that long instead, and
 * streams the recording in "record packets" (see send_record_packet).
 */
#include "main.h"
#include "scope.h"
#include "generator.h"
#include "logic.h"
#include "testtraffic.h"

extern ADC_HandleTypeDef hadc1, hadc2, hadc5;
extern TIM_HandleTypeDef htim2, htim6;
extern UART_HandleTypeDef huart2;

#define SAMPLES 1000             /* samples per channel in one packet */
#define TIM6_CLOCK 10000000UL    /* TIM6 counts at 170 MHz / 17 = 10 MHz */

/* Sample rates the PC can choose (samples per second, per channel). */
static const uint32_t RATES[] = {
  1000, 2500, 5000, 10000, 25000, 50000,
  100000, 250000, 500000, 1000000, 2000000
};
#define RATE_COUNT (sizeof(RATES) / sizeof(RATES[0]))

/* ADC sampling time for each rate above (in ADC clock cycles, 42.5 MHz).
 * While "sampling", a tiny capacitor inside the ADC charges up to the pin
 * voltage through the source's resistance. A source like a resistor
 * divider (about 5 kOhm) needs a LONG time, or it reads too low. So we use
 * the longest time that still fits: sampling + 12.5 conversion cycles must
 * be shorter than one sample period. E.g. 50 kS/s = 20 us per sample,
 * 640.5 + 12.5 cycles = 15.4 us: fits. 2 MS/s = 0.5 us: only 6.5 fits. */
static const uint32_t SAMPLE_TIMES[] = {
  ADC_SAMPLETIME_640CYCLES_5, ADC_SAMPLETIME_640CYCLES_5,   /* 1k, 2.5k  */
  ADC_SAMPLETIME_640CYCLES_5, ADC_SAMPLETIME_640CYCLES_5,   /* 5k, 10k   */
  ADC_SAMPLETIME_640CYCLES_5, ADC_SAMPLETIME_640CYCLES_5,   /* 25k, 50k  */
  ADC_SAMPLETIME_247CYCLES_5,                               /* 100k: 6.1 us */
  ADC_SAMPLETIME_92CYCLES_5,                                /* 250k: 2.5 us */
  ADC_SAMPLETIME_47CYCLES_5,                                /* 500k: 1.4 us */
  ADC_SAMPLETIME_24CYCLES_5,                                /* 1M: 0.87 us  */
  ADC_SAMPLETIME_6CYCLES_5                                  /* 2M: 0.45 us  */
};

static uint16_t ch1[SAMPLES];             /* filled by DMA from ADC1 */
static uint16_t ch2[SAMPLES];             /* filled by DMA from ADC2 */
static volatile int adcs_done;            /* +1 when an ADC's DMA finishes */
static volatile uint8_t rate_index = 5;   /* start at 50 000 samples/s */
static uint8_t rx_byte;                   /* last byte received from the PC */
static uint8_t gen_command[12];           /* the 12 bytes after a 'G' */
static uint8_t shape_command[GEN_POINTS + 2];   /* the 102 bytes after a 'W' */
static uint8_t phase_command[4];          /* the 4 bytes after a 'P' */
static uint8_t logic_command[6];          /* the 6 bytes after an 'L' */
static uint8_t record_command[5];         /* the 5 bytes after an 'R' */
static volatile uint8_t receiving;        /* 'G', 'W', 'P', 'L' or 'R' while receiving its bytes, else 0 */
static volatile uint8_t logic_ready;      /* 1 = logic_command[] is complete */
static volatile uint8_t record_ready;     /* 1 = record_command[] is complete */
static uint32_t record_ms;                /* timer mode: record this long next */
static volatile uint8_t gen_ready;        /* 1 = gen_command[] is complete */
static volatile uint8_t shape_ready;      /* 1 = shape_command[] is complete */
static volatile uint8_t phase_ready;      /* 1 = phase_command[] is complete */

static uint32_t period_ticks, high_ticks; /* frequency counter results */
static uint32_t last_edge_ms;             /* when it last saw a signal */

/* ---------- start-up ---------- */

void scope_init(void)
{
  /* Calibrate each ADC once (the chip measures its own small errors). */
  HAL_ADCEx_Calibration_Start(&hadc1, ADC_SINGLE_ENDED);
  HAL_ADCEx_Calibration_Start(&hadc2, ADC_SINGLE_ENDED);
  HAL_ADCEx_Calibration_Start(&hadc5, ADC_SINGLE_ENDED);

  /* TIM2 in "PWM input" mode (set in CubeMX): at every rising edge on D3 it
   * copies its count to CCR2 (= period) and restarts from 0; at every
   * falling edge it copies the count to CCR1 (= high time). */
  HAL_TIM_IC_Start(&htim2, TIM_CHANNEL_1);
  HAL_TIM_IC_Start(&htim2, TIM_CHANNEL_2);

  HAL_UART_Receive_IT(&huart2, &rx_byte, 1);  /* wait for a byte from the PC */
}

/* ---------- interrupt callbacks (HAL calls these) ---------- */

void HAL_ADC_ConvCpltCallback(ADC_HandleTypeDef *hadc)
{
  (void)hadc;
  adcs_done++;              /* the DMA has filled ch1 or ch2 */
}

/* Messages from the PC (numbers low byte first; ch = 0 for CH1, 1 for CH2):
 *   0..10  one byte: the sample rate
 *   'G'  ch (1)  wave (1)  frequency Hz (4)  amplitude mV (2)  offset mV (2)
 *        on (1)  check
 *   'W'  ch (1)  100 shape points (1 byte each, 0 = bottom, 255 = top)  check
 *   'P'  phase in degrees (2)  coupled (1)  check
 *   'L'  logic mode on (1)  rate index (1)  trigger mode (1)
 *        trigger channel (1)  test traffic on (1)  check
 *   'R'  record time in ms (4)  check   (0 = stop a recording)
 * check (1 byte) = the bytes between the letter and the check added up
 * (only the low 8 bits).
 * This runs in an interrupt, so it only stores the bytes. scope_run()
 * applies them later. Each letter has its own buffer, so a 'W' followed
 * at once by a 'G' (that is what the PC sends) does not overwrite it.
 * (Two messages with the SAME letter before scope_run() applies the first
 * would overwrite it, so the PC sends at most one of each per packet.)
 * Adding a new message: a new letter, a buffer, a flag, and 2 lines here. */
void HAL_UART_RxCpltCallback(UART_HandleTypeDef *huart)
{
  if (receiving == 'G') {
    gen_ready = 1;          /* all bytes after 'G' have arrived */
  } else if (receiving == 'W') {
    shape_ready = 1;        /* all bytes after 'W' have arrived */
  } else if (receiving == 'P') {
    phase_ready = 1;        /* all bytes after 'P' have arrived */
  } else if (receiving == 'L') {
    logic_ready = 1;        /* all bytes after 'L' have arrived */
  } else if (receiving == 'R') {
    record_ready = 1;       /* all bytes after 'R' have arrived */
  } else if (rx_byte == 'G') {
    receiving = 'G';        /* receive the next 12 bytes into gen_command[] */
    HAL_UART_Receive_IT(huart, gen_command, sizeof(gen_command));
    return;
  } else if (rx_byte == 'W') {
    receiving = 'W';        /* receive the next 102 bytes into shape_command[] */
    HAL_UART_Receive_IT(huart, shape_command, sizeof(shape_command));
    return;
  } else if (rx_byte == 'P') {
    receiving = 'P';        /* receive the next 4 bytes into phase_command[] */
    HAL_UART_Receive_IT(huart, phase_command, sizeof(phase_command));
    return;
  } else if (rx_byte == 'L') {
    receiving = 'L';        /* receive the next 6 bytes into logic_command[] */
    HAL_UART_Receive_IT(huart, logic_command, sizeof(logic_command));
    return;
  } else if (rx_byte == 'R') {
    receiving = 'R';        /* receive the next 5 bytes into record_command[] */
    HAL_UART_Receive_IT(huart, record_command, sizeof(record_command));
    return;
  } else if (rx_byte < RATE_COUNT) {
    rate_index = rx_byte;   /* the PC chose a new sample rate */
  }
  receiving = 0;
  HAL_UART_Receive_IT(huart, &rx_byte, 1);    /* wait for the next byte */
}

void HAL_UART_ErrorCallback(UART_HandleTypeDef *huart)
{
  receiving = 0;                              /* forget a half message */
  HAL_UART_Receive_IT(huart, &rx_byte, 1);    /* just start listening again */
}

static uint32_t get16(const uint8_t *p) { return p[0] | (p[1] << 8); }
static uint32_t get32(const uint8_t *p) { return get16(p) | (get16(p + 2) << 16); }

/* Copy a received message (so the next one may come in), and check it:
 * the last byte must be the sum of the others. 1 = good. */
static int copy_and_check(uint8_t *copy, const uint8_t *received, int length)
{
  uint8_t check = 0;
  for (int i = 0; i < length; i++) {
    copy[i] = received[i];
  }
  for (int i = 0; i < length - 1; i++) {
    check += copy[i];
  }
  return check == copy[length - 1];
}

/* If complete messages arrived, check them and use them. A damaged one is
 * ignored (the PC sends it again when it sees the board didn't change). */
static void apply_commands(void)
{
  uint8_t c[GEN_POINTS + 2];

  if (shape_ready) {        /* first the shape: the 'G' after it may select it */
    shape_ready = 0;
    if (copy_and_check(c, shape_command, sizeof(shape_command))) {
      generator_set_custom(c[0], c + 1);
    }
  }
  if (gen_ready) {
    gen_ready = 0;
    if (copy_and_check(c, gen_command, sizeof(gen_command))) {
      generator_set(c[0], c[1], get32(c + 2), get16(c + 6), get16(c + 8),
                    c[10]);
    }
  }
  if (phase_ready) {
    phase_ready = 0;
    if (copy_and_check(c, phase_command, sizeof(phase_command))) {
      generator_set_phase(get16(c), c[2]);
    }
  }
  if (logic_ready) {
    logic_ready = 0;
    if (copy_and_check(c, logic_command, sizeof(logic_command))) {
      logic_set(c);
      testtraffic_enable(logic_settings()->test_on);
    }
  }
  if (record_ready) {
    record_ready = 0;
    if (copy_and_check(c, record_command, sizeof(record_command))) {
      record_ms = get32(c);   /* scope_run() starts the recording */
    }
  }
}

/* ---------- 1. capture both channels ---------- */

/* Set the sampling time of A0 and A1 for this rate (table SAMPLE_TIMES). */
static void set_sampling_time(uint8_t index)
{
  static int current = -1;              /* only change it when needed */
  if (current == index) {
    return;
  }
  ADC_ChannelConfTypeDef c = {0};       /* same as CubeMX, except the time */
  c.Rank = ADC_REGULAR_RANK_1;
  c.SingleDiff = ADC_SINGLE_ENDED;
  c.OffsetNumber = ADC_OFFSET_NONE;
  c.SamplingTime = SAMPLE_TIMES[index];
  c.Channel = ADC_CHANNEL_1;            /* A0 on ADC1 */
  HAL_ADC_ConfigChannel(&hadc1, &c);
  c.Channel = ADC_CHANNEL_2;            /* A1 on ADC2 */
  HAL_ADC_ConfigChannel(&hadc2, &c);
  current = index;
}

/* Returns 1 when ch1/ch2 are full, 0 if the PC changed the rate meanwhile. */
static int capture(uint8_t index)
{
  set_sampling_time(index);             /* the ADCs are stopped here */

  /* TIM6 overflows (and starts both ADCs) every TIM6_CLOCK/rate ticks. */
  __HAL_TIM_SET_AUTORELOAD(&htim6, TIM6_CLOCK / RATES[index] - 1);
  __HAL_TIM_SET_COUNTER(&htim6, 0);

  adcs_done = 0;
  HAL_ADC_Start_DMA(&hadc1, (uint32_t *)ch1, SAMPLES);  /* armed, waiting... */
  HAL_ADC_Start_DMA(&hadc2, (uint32_t *)ch2, SAMPLES);
  HAL_TIM_Base_Start(&htim6);                           /* ...go! */

  while (adcs_done < 2 && rate_index == index) {
    /* wait: the DMA copies every result into ch1/ch2 by itself */
  }

  HAL_TIM_Base_Stop(&htim6);
  HAL_ADC_Stop_DMA(&hadc1);
  HAL_ADC_Stop_DMA(&hadc2);
  return adcs_done == 2;
}

/* ---------- 2. supply voltage from the built-in reference ---------- */

/* The chip has a fixed internal reference voltage, VREFINT (about 1.21 V).
 * At the factory, ST measured it with a 3.0 V supply and stored the
 * reading in memory at VREFINT_CAL_ADDR. If we read a smaller number now,
 * our supply is higher than 3.0 V, and so on. Result in millivolts. */
uint32_t scope_measure_vdda_mv(void)
{
  uint32_t sum = 0;
  for (int i = 0; i < 16; i++) {            /* average 16 readings */
    HAL_ADC_Start(&hadc5);
    HAL_ADC_PollForConversion(&hadc5, 10);
    sum += HAL_ADC_GetValue(&hadc5);
  }
  uint32_t vrefint = sum / 16;
  if (vrefint == 0) {
    return 3300;                            /* should never happen */
  }
  return VREFINT_CAL_VREF * (uint32_t)(*VREFINT_CAL_ADDR) / vrefint;
}

/* ---------- 3. frequency counter ---------- */

static void read_frequency_counter(void)
{
  /* The CC2 flag is set at each rising edge: a full period was measured. */
  if (__HAL_TIM_GET_FLAG(&htim2, TIM_FLAG_CC2)) {
    period_ticks = HAL_TIM_ReadCapturedValue(&htim2, TIM_CHANNEL_2) + 1;
    high_ticks = HAL_TIM_ReadCapturedValue(&htim2, TIM_CHANNEL_1) + 1;
    last_edge_ms = HAL_GetTick();
  } else if (HAL_GetTick() - last_edge_ms > 1500) {
    period_ticks = 0;                       /* no edge for 1.5 s: no signal */
    high_ticks = 0;
  }
}

/* ---------- 4. send one packet ---------- */

/* Packet (numbers are little-endian, low byte first):
 *   0  2 bytes  start marker A5 5A
 *   2  4 bytes  sample rate (samples per second, per channel)
 *   6  2 bytes  number of samples per channel (SAMPLES)
 *   8  2 bytes  supply voltage VDDA in mV (from VREFINT)
 *  10  4 bytes  frequency counter period, in 170 MHz ticks (0 = no signal)
 *  14  4 bytes  frequency counter high time, in 170 MHz ticks
 *  18  1 byte   continuity: 1 = probe A3 touches GND
 *  19  1 byte   packet counter
 *  The generator (see generator.h):
 *  20  1 byte   table points (GEN_POINTS)
 *  21  2 bytes  channel 2 phase, degrees
 *  23  1 byte   coupled: 1 = channel 2 runs on channel 1's timer
 *  24  15 bytes generator channel 1 (A2), see put_channel() below
 *  39  15 bytes generator channel 2 (D12)
 *  54  SAMPLES x 2 bytes  channel 1 (A0), 0..4095
 *      SAMPLES x 2 bytes  channel 2 (A1), 0..4095
 *  end 2 bytes  checksum: sum of all bytes after the start marker
 *
 * Logic packet (logic analyzer mode): the same 54-byte header, but the
 * start marker is A5 5B, the rate is the logic sample rate and the number
 * of samples is LOGIC_SAMPLES. Then:
 *  54  2 bytes  trigger index: the sample with the trigger edge
 *               (0xFFFF = not found or no trigger)
 *  56  1 byte   trigger mode (logic.h)
 *  57  1 byte   trigger channel 0..7
 *  58  1 byte   flags: bit 0 = triggered, bit 1 = test traffic on
 *  59  1 byte   rate index
 *  60  LOGIC_SAMPLES bytes: one sample each, bit n = input PCn
 *  end 2 bytes  checksum: sum of all bytes after the start marker
 *
 * Record packet (timer mode, see logic_record() in logic.c), a short
 * header of its own:
 *   0  2 bytes  start marker A5 5C
 *   2  2 bytes  packet number: 0, 1, 2, ... (a gap = a lost packet)
 *   4  2 bytes  number of bytes of runs that follow (a multiple of 3)
 *   6  1 byte   flags: RECORD_LAST, RECORD_OVERFLOW, RECORD_STOPPED
 *   7  1 byte   rate index
 *   8  4 bytes  samples recorded so far
 *  12  the runs: 3 bytes each = the 8 inputs + how many samples (2 bytes)
 *  end 2 bytes  checksum: sum of all bytes after the start marker
 */
static void put16(uint8_t *p, uint32_t v) { p[0] = v; p[1] = v >> 8; }
static void put32(uint8_t *p, uint32_t v) { put16(p, v); put16(p + 2, v >> 16); }

/* One generator channel, 15 bytes:
 *   +0  wave: 0 sine, 1 square, 2 triangle, 3 sawtooth, 4 custom
 *   +1  on: 1 = output on
 *   +2  frequency asked for, Hz (4 bytes)
 *   +6  timer prescaler PSC (2)
 *   +8  timer period ARR (2)  (real frequency = 170 MHz/(PSC+1)/(ARR+1)/points)
 *  +10  amplitude, mV peak to peak (2)
 *  +12  offset (middle level), mV (2)
 *  +14  custom shape check (its 100 bytes added up, low 8 bits) */
static void put_channel(uint8_t *p, uint8_t ch)
{
  const GeneratorSettings *gen = generator_settings(ch);
  p[0] = gen->wave;
  p[1] = gen->on;
  put32(p + 2, gen->freq_hz);
  put16(p + 6, gen->prescaler);
  put16(p + 8, gen->period);
  put16(p + 10, gen->amplitude_mv);
  put16(p + 12, gen->offset_mv);
  p[14] = gen->custom_check;
}

static uint16_t sum_bytes(const void *data, int length)
{
  const uint8_t *p = data;
  uint16_t sum = 0;
  for (int i = 0; i < length; i++) {
    sum += p[i];
  }
  return sum;
}

/* The 54-byte header that starts both kinds of packet. */
static void make_header(uint8_t *header, uint8_t marker, uint32_t rate,
                        uint32_t samples, uint32_t vdda_mv, uint8_t continuity)
{
  static uint8_t counter;

  header[0] = 0xA5;
  header[1] = marker;
  put32(header + 2, rate);
  put16(header + 6, samples);
  put16(header + 8, vdda_mv);
  put32(header + 10, period_ticks);
  put32(header + 14, high_ticks);
  header[18] = continuity;
  header[19] = counter++;
  header[20] = GEN_POINTS;
  put16(header + 21, generator_phase());
  header[23] = generator_coupled();
  put_channel(header + 24, 0);
  put_channel(header + 39, 1);
}

static void send_packet(uint32_t rate, uint32_t vdda_mv, uint8_t continuity)
{
  uint8_t header[54];
  uint8_t checksum[2];

  make_header(header, 0x5A, rate, SAMPLES, vdda_mv, continuity);

  /* The STM32 stores uint16_t low byte first, so ch1/ch2 can be sent as is. */
  uint16_t sum = sum_bytes(header + 2, sizeof(header) - 2)
               + sum_bytes(ch1, sizeof(ch1)) + sum_bytes(ch2, sizeof(ch2));
  put16(checksum, sum);

  HAL_UART_Transmit(&huart2, header, sizeof(header), 100);
  HAL_UART_Transmit(&huart2, (uint8_t *)ch1, sizeof(ch1), 100);
  HAL_UART_Transmit(&huart2, (uint8_t *)ch2, sizeof(ch2), 100);
  HAL_UART_Transmit(&huart2, checksum, sizeof(checksum), 100);
}

static void send_logic_packet(uint32_t vdda_mv, uint8_t continuity)
{
  const LogicSettings *s = logic_settings();
  uint8_t header[60];
  uint8_t checksum[2];

  make_header(header, 0x5B, logic_rate(), LOGIC_SAMPLES, vdda_mv, continuity);
  uint16_t trigger = logic_find_trigger();
  put16(header + 54, trigger);
  header[56] = s->trig_mode;
  header[57] = s->trig_ch;
  header[58] = (trigger != LOGIC_NO_TRIGGER) | (s->test_on << 1);
  header[59] = s->rate_index;

  uint16_t sum = sum_bytes(header + 2, sizeof(header) - 2)
               + sum_bytes(logic_buffer(), LOGIC_SAMPLES);
  put16(checksum, sum);

  HAL_UART_Transmit(&huart2, header, sizeof(header), 100);
  HAL_UART_Transmit(&huart2, (uint8_t *)logic_buffer(), LOGIC_SAMPLES, 100);
  HAL_UART_Transmit(&huart2, checksum, sizeof(checksum), 100);
}

static void send_record_packet(const uint8_t *runs, uint16_t length,
                               uint8_t flags, uint32_t done, uint16_t number)
{
  uint8_t header[12];
  uint8_t checksum[2];

  header[0] = 0xA5;
  header[1] = 0x5C;
  put16(header + 2, number);
  put16(header + 4, length);
  header[6] = flags;
  header[7] = logic_settings()->rate_index;
  put32(header + 8, done);
  put16(checksum, sum_bytes(header + 2, sizeof(header) - 2)
                  + sum_bytes(runs, length));

  HAL_UART_Transmit(&huart2, header, sizeof(header), 100);
  if (length > 0) {
    HAL_UART_Transmit(&huart2, (uint8_t *)runs, length, 100);
  }
  HAL_UART_Transmit(&huart2, checksum, sizeof(checksum), 100);
  HAL_GPIO_TogglePin(LD2_GPIO_Port, LD2_Pin);   /* blinks fast while recording */
}

/* A recording stops early when the PC sends new logic settings or 'R'. */
static int record_stop(void)
{
  return logic_ready || record_ready;
}

/* ---------- the whole round ---------- */

void scope_run(void)
{
  apply_commands();         /* new generator settings or shape from the PC? */
  int logic_mode = logic_settings()->on;
  uint8_t index = rate_index;
  if (logic_mode && record_ms > 0) {     /* timer mode: record, then go on */
    uint32_t ms = record_ms;
    record_ms = 0;
    logic_record(ms, record_stop, send_record_packet);
    return;
  }
  record_ms = 0;            /* (only in logic mode) */
  if (logic_mode) {
    if (!logic_capture(&logic_ready)) {
      return;               /* new logic settings arrived: start again */
    }
  } else if (!capture(index)) {
    return;                 /* the PC changed the rate: start again */
  }
  uint32_t vdda_mv = scope_measure_vdda_mv();
  read_frequency_counter();
  /* The pull-up keeps A3 high. Touching GND through a wire pulls it low. */
  uint8_t continuity =
      HAL_GPIO_ReadPin(CONTINUITY_GPIO_Port, CONTINUITY_Pin) == GPIO_PIN_RESET;

  if (logic_mode) {
    send_logic_packet(vdda_mv, continuity);
  } else {
    send_packet(RATES[index], vdda_mv, continuity);
  }
  HAL_GPIO_TogglePin(LD2_GPIO_Port, LD2_Pin);   /* blinks: "I am alive" */
}
