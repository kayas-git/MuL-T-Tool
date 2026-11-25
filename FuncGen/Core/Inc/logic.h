/* logic.h - the logic analyzer: 8 digital inputs PC0..PC7 (see logic.c). */
#ifndef LOGIC_H
#define LOGIC_H

#include <stdint.h>

#define LOGIC_SAMPLES 8192      /* samples in one capture (1 byte each) */
#define LOGIC_RATE_COUNT 10     /* number of sample rates, see logic.c */
#define LOGIC_NO_TRIGGER 0xFFFF /* "the trigger edge was not found" */

/* Trigger modes (which edge on the trigger channel starts the picture). */
#define TRIG_NONE    0          /* free running: show every capture */
#define TRIG_RISING  1          /* low -> high */
#define TRIG_FALLING 2          /* high -> low */
#define TRIG_ANY     3          /* either edge */

typedef struct {
  uint8_t on;           /* 1 = logic analyzer mode (instead of the scope) */
  uint8_t rate_index;   /* 0..LOGIC_RATE_COUNT-1, see LOGIC_RATES in logic.c */
  uint8_t trig_mode;    /* TRIG_NONE .. TRIG_ANY */
  uint8_t trig_ch;      /* 0..7 = PC0..PC7 */
  uint8_t test_on;      /* 1 = the board sends test traffic (testtraffic.c) */
} LogicSettings;

/* Use new settings: the 5 bytes of an 'L' message (see scope.c). */
void logic_set(const uint8_t *c);
const LogicSettings *logic_settings(void);
uint32_t logic_rate(void);          /* samples per second right now */

/* Take LOGIC_SAMPLES samples. Gives up (returns 0) as soon as *stop
 * becomes non-zero; returns 1 when the buffer is full. */
int logic_capture(volatile uint8_t *stop);
const uint8_t *logic_buffer(void);

/* Index of the first trigger edge after the pre-trigger part, or
 * LOGIC_NO_TRIGGER. */
uint16_t logic_find_trigger(void);

#endif
