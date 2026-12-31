#ifndef UART_REPLAY_RX_H
#define UART_REPLAY_RX_H
#include <stdint.h>
#ifdef _WIN32
# define API __declspec(dllexport)
#else
# define API
#endif
enum rx_event { RX_HT = 1, RX_TC = 2, RX_IDLE = 3 };

/* Test adapter for one receiver. Reset is called before each stream.
 * ring is readable for capacity bytes. Write at most capacity bytes to out.
 * Return the number actually delivered by the application on this event.
 * The harness presents a CPU-readable, coherent circular buffer. */
API void rx_reset(uint16_t capacity);
API uint16_t rx_event(uint8_t cause, uint16_t size,
                      const uint8_t *ring, uint8_t *out);
#endif
