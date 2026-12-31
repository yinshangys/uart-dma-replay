/* Capture the bytes handed to UserDataTreatment instead of waiting for UART TXE. */
#include "rx.h"
#include <string.h>

typedef struct { uint8_t unused; } UART_HandleTypeDef;
#define __IO volatile
static UART_HandleTypeDef port;
static uint8_t *sink;
static uint16_t delivered;
static int ready;

static void UserDataTreatment(UART_HandleTypeDef *huart, uint8_t *data, uint16_t count);

#include "upstream.inc"

static void UserDataTreatment(UART_HandleTypeDef *huart, uint8_t *data, uint16_t count)
{
    (void)huart;
    if (delivered > RX_BUFFER_SIZE || count > RX_BUFFER_SIZE - delivered) {
        delivered = UINT16_MAX;
        return;
    }
    memcpy(sink + delivered, data, count);
    delivered += count;
}

API void rx_reset(uint16_t capacity)
{
    ready = (capacity == RX_BUFFER_SIZE);
    memset(aRXBufferUser, 0, sizeof aRXBufferUser);
    memset(aRXBufferA, 0, sizeof aRXBufferA);
    memset(aRXBufferB, 0, sizeof aRXBufferB);
    /* StartReception sets these two buffer pointers and the received count. */
    pBufferReadyForReception = aRXBufferA;
    pBufferReadyForUser = aRXBufferB;
    uwNbReceivedChars = 0;
    old_pos = 0;
    delivered = 0;
    sink = NULL;
}

API uint16_t rx_event(uint8_t cause, uint16_t size, const uint8_t *ring, uint8_t *out)
{
    (void)cause;
    if (!ready || size > RX_BUFFER_SIZE) return UINT16_MAX;
    memcpy(aRXBufferUser, ring, RX_BUFFER_SIZE);
    sink = out;
    delivered = 0;
    HAL_UARTEx_RxEventCallback(&port, size);
    sink = NULL;
    return delivered;
}
