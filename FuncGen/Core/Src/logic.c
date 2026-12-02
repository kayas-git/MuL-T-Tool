/* logic.c - the logic analyzer: record 8 digital pins at once.
 *
 * The 8 inputs are PC0..PC7. They are the lowest 8 bits of one register,
 * GPIOC->IDR ("input data register"): bit 0 = PC0, bit 1 = PC1, ... So ONE
 * byte read of that register is one sample of all 8 channels.
 *
 * Who does the reading? Not the CPU (too slow and too irregular), but the
 * DMA, paced by a timer:
 *   TIM4 counts at 170 MHz. Every (ARR + 1) counts it overflows ("update")
 *   and asks DMA1 channel 5 for one transfer: one byte from GPIOC->IDR to
 *   the next place in samples[]. After LOGIC_SAMPLES transfers the DMA
 *   stops by itself.
 * So the sample rate is 170 MHz / (ARR + 1), as steady as the crystal.
 *
 * The trigger is done afterwards, in software: we look for the wanted edge
 * in the recorded samples (logic_find_trigger). The PC then draws the
 * picture so that the edge is always at the same place on the screen.
 */
#include "main.h"
#include "logic.h"

extern TIM_HandleTypeDef htim4;
extern DMA_HandleTypeDef hdma_tim4_up;

#define TIM4_CLOCK 170000000UL       /* TIM4 counts at the full 170 MHz */
#define PRE_TRIGGER (LOGIC_SAMPLES / 8)   /* samples kept BEFORE the trigger */

/* Samples per second. 170 MHz divided by each one gives a whole number,
 * so every rate is exact. 10 MS/s (every 17 clocks) is the fastest the DMA
 * keeps up with while the generators also use DMA. */
static const uint32_t LOGIC_RATES[LOGIC_RATE_COUNT] = {
  10000, 20000, 50000, 100000, 200000, 500000,
  1000000, 2000000, 5000000, 10000000
};

static uint8_t samples[LOGIC_SAMPLES];   /* filled by the DMA */
static LogicSettings settings = { 0, 6, TRIG_NONE, 0, 0 };   /* 1 MS/s */

void logic_set(const uint8_t *c)
{
  settings.on = c[0] != 0;
  settings.rate_index = c[1] < LOGIC_RATE_COUNT ? c[1] : 6;
  settings.trig_mode = c[2] <= TRIG_ANY ? c[2] : TRIG_NONE;
  settings.trig_ch = c[3] & 7;
  settings.test_on = c[4] != 0;
}

const LogicSettings *logic_settings(void) { return &settings; }
uint32_t logic_rate(void) { return LOGIC_RATES[settings.rate_index]; }
const uint8_t *logic_buffer(void) { return samples; }

int logic_capture(volatile uint8_t *stop)
{
  /* 1. timer stopped, its DMA request off, DMA channel free */
  __HAL_TIM_DISABLE(&htim4);
  __HAL_TIM_DISABLE_DMA(&htim4, TIM_DMA_UPDATE);
  HAL_DMA_Abort(&hdma_tim4_up);

  /* 2. the sample rate */
  __HAL_TIM_SET_AUTORELOAD(&htim4, TIM4_CLOCK / logic_rate() - 1);
  __HAL_TIM_SET_COUNTER(&htim4, 0);

  /* 3. arm the DMA: from GPIOC->IDR (always the same address) into
   *    samples[] (the address goes up by one after each byte) */
  HAL_DMA_Start(&hdma_tim4_up, (uint32_t)&GPIOC->IDR, (uint32_t)samples,
                LOGIC_SAMPLES);

  /* 4. go: every timer overflow now moves one byte */
  __HAL_TIM_ENABLE_DMA(&htim4, TIM_DMA_UPDATE);
  __HAL_TIM_ENABLE(&htim4);

  /* 5. wait. The DMA counts the bytes still to do down to 0. */
  while (__HAL_DMA_GET_COUNTER(&hdma_tim4_up) != 0 && !*stop) {
  }
  int full = __HAL_DMA_GET_COUNTER(&hdma_tim4_up) == 0;

  /* 6. stop everything again */
  __HAL_TIM_DISABLE(&htim4);
  __HAL_TIM_DISABLE_DMA(&htim4, TIM_DMA_UPDATE);
  HAL_DMA_Abort(&hdma_tim4_up);
  return full;
}

uint16_t logic_find_trigger(void)
{
  if (settings.trig_mode == TRIG_NONE) {
    return LOGIC_NO_TRIGGER;
  }
  uint8_t bit = 1 << settings.trig_ch;
  /* Start after the pre-trigger part, so there is always something to
   * show before the edge. */
  for (int i = PRE_TRIGGER; i < LOGIC_SAMPLES; i++) {
    int before = (samples[i - 1] & bit) != 0;
    int now = (samples[i] & bit) != 0;
    int rising = !before && now;
    int falling = before && !now;
    if ((settings.trig_mode == TRIG_RISING && rising) ||
        (settings.trig_mode == TRIG_FALLING && falling) ||
        (settings.trig_mode == TRIG_ANY && (rising || falling))) {
      return i;
    }
  }
  return LOGIC_NO_TRIGGER;
}

/* ---------- timer mode: record for a while, streamed to the PC ----------
 *
 * A normal capture is only LOGIC_SAMPLES (8192) samples: at 1 MS/s that
 * is 8 ms. To record for seconds we:
 *   1. let the DMA go round and round samples[] ("circular" mode): after
 *      the last place it starts again at the first. samples[] is now a
 *      "ring" that always holds the newest 8192 samples.
 *   2. read the new samples out of the ring with the CPU, before the DMA
 *      comes round again and writes over them,
 *   3. squeeze them: digital signals stay the same for a long time, so
 *      instead of "0F 0F 0F 0F 0F 0E 0E" we send "0F five times, 0E two
 *      times". One such (value, count) pair is a "run", 3 bytes. A count
 *      is at most 65535; a longer quiet time is simply two runs.
 *      This is called run-length encoding.
 *   4. send the runs to the PC in small packets while recording goes on.
 * If the inputs change too often, there are more runs than the USB link
 * can carry. Then the CPU falls behind, the DMA writes over samples we did
 * not read yet, and we stop and tell the PC (RECORD_OVERFLOW) instead of
 * sending wrong data.
 */
#define RING_MASK (LOGIC_SAMPLES - 1)   /* LOGIC_SAMPLES is a power of 2 */
#define OUT_MAX 1500                    /* bytes of runs per packet (500 runs) */
#define LINK_BYTES 425000UL             /* USART2 sends about this many bytes/s */
#define SEND_MS 100                     /* send at least every 100 ms */

static volatile uint32_t laps;          /* +1 each time the DMA went round */
static uint8_t out[OUT_MAX + 3];        /* runs waiting to be sent */

static void lap_done(DMA_HandleTypeDef *hdma)
{
  (void)hdma;
  laps++;                               /* (an interrupt: the DMA wrapped) */
}

/* How many samples the DMA has written since the start, in total. */
static uint32_t samples_written(void)
{
  uint32_t l, left;
  do {                                  /* read both without the interrupt */
    l = laps;                           /* changing laps in between */
    left = __HAL_DMA_GET_COUNTER(&hdma_tim4_up);
  } while (l != laps);
  return l * LOGIC_SAMPLES + (LOGIC_SAMPLES - left);
}

/* Stop TIM4 and the DMA, and set the DMA's mode (normal or circular). */
static void dma_mode(uint32_t mode)
{
  __HAL_TIM_DISABLE(&htim4);
  __HAL_TIM_DISABLE_DMA(&htim4, TIM_DMA_UPDATE);
  HAL_DMA_Abort(&hdma_tim4_up);
  hdma_tim4_up.Init.Mode = mode;
  HAL_DMA_Init(&hdma_tim4_up);
}

/* (optimize("O2"): the compiler makes this one function fast even in the
 * Debug build, so the CPU keeps up with the fast sample rates.) */
__attribute__((optimize("O2")))
void logic_record(uint32_t duration_ms, int (*stop)(void), LogicSendFn send)
{
  if (duration_ms > LOGIC_MAX_RECORD_MS) {
    duration_ms = LOGIC_MAX_RECORD_MS;
  }
  uint32_t wanted = (uint64_t)logic_rate() * duration_ms / 1000;
  uint32_t done = 0;        /* samples read out of the ring so far */
  uint8_t value = 0;        /* the run being counted: its value ... */
  uint32_t run = 0;         /* ... and how many samples long it is */
  int length = 0;           /* bytes waiting in out[] */
  uint8_t flags = 0;
  uint16_t number = 0;      /* packet number */
  uint32_t last_send = HAL_GetTick();
  const volatile uint8_t *ring = samples;   /* (volatile: the DMA changes it) */

  /* Sending waits until the bytes are out, and meanwhile nobody reads
   * the ring. So a packet must be short enough to go out while the DMA
   * fills only half of the ring: at 1 MS/s that is 1500 bytes, at
   * 10 MS/s only about 170. */
  uint32_t limit = (uint64_t)LINK_BYTES * (LOGIC_SAMPLES / 2) / logic_rate();
  if (limit > OUT_MAX) {
    limit = OUT_MAX;
  }
  limit -= limit % 3;       /* whole runs */

  /* start: like logic_capture(), but circular and with an interrupt at
   * every wrap-around (it counts the laps) */
  dma_mode(DMA_CIRCULAR);
  hdma_tim4_up.XferCpltCallback = lap_done;
  hdma_tim4_up.XferHalfCpltCallback = NULL;   /* (no half-way interrupt) */
  laps = 0;
  __HAL_TIM_SET_AUTORELOAD(&htim4, TIM4_CLOCK / logic_rate() - 1);
  __HAL_TIM_SET_COUNTER(&htim4, 0);
  HAL_DMA_Start_IT(&hdma_tim4_up, (uint32_t)&GPIOC->IDR, (uint32_t)samples,
                   LOGIC_SAMPLES);
  __HAL_TIM_ENABLE_DMA(&htim4, TIM_DMA_UPDATE);
  __HAL_TIM_ENABLE(&htim4);

  while (done < wanted) {
    if (stop()) {
      flags |= RECORD_STOPPED;
      break;
    }
    /* the new samples: from `done` up to what the DMA has written, but
     * not more than out[] has room for (each sample adds at most 1 run) */
    uint32_t from = done;
    uint32_t end = samples_written();
    if (end > wanted) {
      end = wanted;
    }
    uint32_t room = (limit - length) / 3;
    if ((int32_t)(end - done) > (int32_t)room) {
      end = done + room;
    }
    for (; (int32_t)(end - done) > 0; done++) {
      uint8_t b = ring[done & RING_MASK];
      if (b == value && run < 0xFFFF) {
        run++;                        /* the same as before: count it */
        continue;
      }
      if (run > 0) {                  /* something changed: store the run */
        out[length] = value;
        out[length + 1] = run & 0xFF;
        out[length + 2] = run >> 8;
        length += 3;
      }
      value = b;                      /* and start counting the new one */
      run = 1;
    }
    /* Did the DMA come round and overwrite a sample before we read it?
     * Sample `from` is overwritten by sample number from + LOGIC_SAMPLES. */
    if ((int32_t)(samples_written() - from) > LOGIC_SAMPLES) {
      flags |= RECORD_OVERFLOW;
      break;
    }
    if (length + 3 > (int)limit || HAL_GetTick() - last_send >= SEND_MS) {
      send(out, length, flags, done, number++);   /* (empty = "still busy") */
      length = 0;
      last_send = HAL_GetTick();
    }
  }

  /* the end: stop the DMA, put it back to normal mode for logic_capture() */
  dma_mode(DMA_NORMAL);
  if (run > 0) {                      /* the last run */
    out[length] = value;
    out[length + 1] = run & 0xFF;
    out[length + 2] = run >> 8;
    length += 3;
  }
  send(out, length, flags | RECORD_LAST, done, number);
}
