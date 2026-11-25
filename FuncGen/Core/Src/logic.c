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
