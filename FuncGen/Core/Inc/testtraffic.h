/* testtraffic.h - the board talks UART, I2C and SPI to itself, so the
 * logic analyzer has something to look at (see testtraffic.c). */
#ifndef TESTTRAFFIC_H
#define TESTTRAFFIC_H

#include <stdint.h>

void testtraffic_init(void);         /* call once at start-up */
void testtraffic_enable(uint8_t on);

#endif
