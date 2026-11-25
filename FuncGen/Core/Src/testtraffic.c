/* testtraffic.c - example UART, I2C and SPI signals for the logic analyzer.
 *
 * When switched on, 100 times a second (TIM15 interrupt) the board sends:
 *   UART  on D8 (PA9):  "Hello Mul-T 0\r\n" (the digit counts 0..9),
 *         115200 baud, 8 data bits, no parity, 1 stop bit. This is the real
 *         USART1 peripheral.
 *   I2C   SCL on D15 (PB8), SDA on D14 (PB9), 250 kHz:
 *         write register 0x10 of device 0x42, then read one byte (0x5A).
 *   SPI   SCK D5 (PB4), MOSI D4 (PB5), MISO D10 (PB6), CS D6 (PB10),
 *         mode 0, 500 kHz: the "read flash chip ID" command 0x9F 00 00 00
 *         on MOSI, answered with FF EF 40 18 on MISO.
 *
 * I2C and SPI are a "pretend bus": a real I2C/SPI conversation needs a
 * second chip to answer. So instead the board plays BOTH sides from a
 * table of pin levels. TIM16 overflows every 1 us and asks DMA1 channel 6
 * to copy the next table entry into GPIOB->BSRR, the register that sets
 * and clears GPIOB pins. The result on the wires looks exactly like the
 * real thing, which is all a logic analyzer can see anyway.
 *
 * BSRR trick: writing bit n (0..15) makes pin n high, writing bit n+16
 * makes it low, and pins whose bits are 0 are not touched. So one 32-bit
 * write sets all six test pins at once without disturbing the others.
 */
#include "main.h"
#include "testtraffic.h"

extern TIM_HandleTypeDef htim15, htim16;
extern DMA_HandleTypeDef hdma_tim16_up;
extern UART_HandleTypeDef huart1;

/* the six pins of the pretend I2C and SPI bus, all on GPIOB */
enum { SCL, SDA, SCK, MOSI, MISO, CS, PIN_COUNT };
static const uint16_t PINS[PIN_COUNT] = {
  TEST_SCL_Pin, TEST_SDA_Pin, TEST_SCK_Pin, TEST_MOSI_Pin, TEST_MISO_Pin,
  TEST_CS_Pin
};

#define TABLE_MAX 400
static uint32_t table[TABLE_MAX];    /* BSRR values, one per microsecond */
static int table_length;
static uint8_t level[PIN_COUNT];     /* the pin levels while building it */

static volatile uint8_t enabled;
static char message[] = "Hello Mul-T 0\r\n";   /* [12] = the digit */
static uint8_t counter;

/* ---------- building the table ---------- */

/* Add one table entry: all six pins at their current level[]. */
static void step(void)
{
  uint32_t bsrr = 0;
  for (int p = 0; p < PIN_COUNT; p++) {
    bsrr |= level[p] ? PINS[p] : (uint32_t)PINS[p] << 16;
  }
  if (table_length < TABLE_MAX) {
    table[table_length++] = bsrr;
  }
}

static void idle(int steps)          /* the bus resting: I2C high, CS high */
{
  level[SCL] = 1; level[SDA] = 1; level[CS] = 1;
  level[SCK] = 0; level[MOSI] = 0; level[MISO] = 0;
  for (int i = 0; i < steps; i++) {
    step();
  }
}

/* I2C: 4 steps (4 us) per bit = 250 kHz. SDA may only change while SCL is
 * low; the receiver reads SDA while SCL is high. */
static void i2c_bit(int b)
{
  level[SCL] = 0; level[SDA] = b; step(); step();
  level[SCL] = 1; step(); step();
}

static void i2c_start(void)          /* SDA falls while SCL is high */
{
  level[SCL] = 0; step();            /* (for a repeated start) */
  level[SDA] = 1; step();
  level[SCL] = 1; step();
  level[SDA] = 0; step(); step();
}

static void i2c_stop(void)           /* SDA rises while SCL is high */
{
  level[SCL] = 0; level[SDA] = 0; step(); step();
  level[SCL] = 1; step();
  level[SDA] = 1; step();
}

/* 8 data bits (highest first), then the 9th bit: ACK = 0, NACK = 1. */
static void i2c_byte(uint8_t value, int ack)
{
  for (int i = 7; i >= 0; i--) {
    i2c_bit((value >> i) & 1);
  }
  i2c_bit(ack ? 0 : 1);
}

/* SPI mode 0: 2 steps (2 us) per bit = 500 kHz. Both sides put their bit
 * out while SCK is low; both read it when SCK rises. */
static void spi_byte(uint8_t out, uint8_t in)
{
  for (int i = 7; i >= 0; i--) {
    level[SCK] = 0; level[MOSI] = (out >> i) & 1; level[MISO] = (in >> i) & 1;
    step();
    level[SCK] = 1; step();
  }
}

static void build_table(void)
{
  table_length = 0;
  idle(5);

  /* I2C: "device 0x42, I want to read register 0x10" */
  i2c_start();
  i2c_byte(0x42 << 1 | 0, 1);        /* address + write, device ACKs */
  i2c_byte(0x10, 1);                 /* register number, device ACKs */
  i2c_start();                       /* repeated start */
  i2c_byte(0x42 << 1 | 1, 1);        /* address + read, device ACKs */
  i2c_byte(0x5A, 0);                 /* device answers 0x5A, we NACK: done */
  i2c_stop();
  idle(10);

  /* SPI: "flash chip, what is your ID?" */
  level[CS] = 0; step(); step();     /* select the chip */
  const uint8_t mosi[4] = { 0x9F, 0x00, 0x00, 0x00 };
  const uint8_t miso[4] = { 0xFF, 0xEF, 0x40, 0x18 };
  for (int i = 0; i < 4; i++) {
    spi_byte(mosi[i], miso[i]);
  }
  level[SCK] = 0; step(); step();
  idle(1);                           /* CS high again: end */
}

/* ---------- running it ---------- */

void testtraffic_init(void)
{
  build_table();
  HAL_TIM_Base_Start_IT(&htim15);    /* 100 interrupts per second */
}

void testtraffic_enable(uint8_t on)
{
  enabled = on;
}

/* TIM15: every 10 ms. (HAL calls this for every timer with an interrupt;
 * TIM15 is the only one here.) */
void HAL_TIM_PeriodElapsedCallback(TIM_HandleTypeDef *htim)
{
  if (htim->Instance != TIM15 || !enabled) {
    return;
  }

  /* the pretend I2C + SPI bus: restart the table, 1 entry per us */
  __HAL_TIM_DISABLE(&htim16);
  __HAL_TIM_DISABLE_DMA(&htim16, TIM_DMA_UPDATE);
  HAL_DMA_Abort(&hdma_tim16_up);
  __HAL_TIM_SET_COUNTER(&htim16, 0);
  HAL_DMA_Start(&hdma_tim16_up, (uint32_t)table, (uint32_t)&GPIOB->BSRR,
                table_length);
  __HAL_TIM_ENABLE_DMA(&htim16, TIM_DMA_UPDATE);
  __HAL_TIM_ENABLE(&htim16);

  /* the real UART (skipped if the last message is somehow still going) */
  if (huart1.gState == HAL_UART_STATE_READY) {
    message[12] = '0' + counter;
    counter = (counter + 1) % 10;
    HAL_UART_Transmit_IT(&huart1, (uint8_t *)message, sizeof(message) - 1);
  }
}
