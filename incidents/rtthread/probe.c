/* Host fixture for RT-Thread #6547. Only symbolic flags and an NDTR sample
 * cross this boundary. RT-Thread records the length in the upper event bits. */
#include "rx.h"
#include <stddef.h>

typedef unsigned int rt_size_t;
typedef uint8_t rt_uint8_t;
typedef int rt_base_t;
typedef struct { unsigned unused; } UART_HandleTypeDef;
struct serial_configure { uint16_t bufsz; };
struct rt_serial_device {
    struct { unsigned open_flag; } parent;
    struct serial_configure config;
};
struct stm32_uart {
    UART_HandleTypeDef handle;
    struct rt_serial_device serial;
    struct { uint16_t remaining_cnt, handle; } dma_rx;
};
enum {
    RT_DEVICE_OFLAG_OPEN = 1, RT_SERIAL_EVENT_RX_DMADONE = 3,
    UART_RX_DMA_IT_HT_FLAG = 11, UART_RX_DMA_IT_TC_FLAG = 12,
    UART_RX_DMA_IT_IDLE_FLAG = 13
};
static unsigned calls, length;
static int failed;
#define RT_NULL NULL
#define RT_ASSERT(expr) do { if (!(expr)) { failed = 1; return; } } while (0)
#define rt_container_of(ptr, type, member) ((type *)((char *)(ptr) - offsetof(type, member)))
#define __HAL_DMA_GET_COUNTER(handle) (*(handle))
static rt_base_t rt_hw_interrupt_disable(void) { return 0; }
static void rt_hw_interrupt_enable(rt_base_t level) { (void)level; }
static void rt_hw_serial_isr(struct rt_serial_device *serial, unsigned event)
{
    if ((event & 255U) != RT_SERIAL_EVENT_RX_DMADONE || ++calls != 1U)
        failed = 1;
    length = event >> 8;
    if (!length || length > serial->config.bufsz)
        failed = 1;
}

#include "branches.inc"

/* A fresh device for each run. words[0] is the saved count after configure.
 * Each subsequent pair stores the reported length, then the new saved count. */
API int rtt_replay(uint16_t capacity, uint16_t n, const uint16_t *irq,
                   const uint16_t *counter, uint16_t *words)
{
    struct stm32_uart uart = {0};
    uart.serial.config.bufsz = capacity;
    failed = 0;
    configure_rx(&uart, &uart.serial, &uart.serial.config);
    *words++ = uart.dma_rx.remaining_cnt;
    for (unsigned i = 0; i < n; ++i) {
        uart.dma_rx.handle = counter[i];
        calls = length = 0;
        switch (irq[i]) {
        case RX_HT: HAL_UART_RxHalfCpltCallback(&uart.handle); break;
        case RX_TC: HAL_UART_RxCpltCallback(&uart.handle); break;
        case RX_IDLE: dma_recv_isr(&uart.serial, UART_RX_DMA_IT_IDLE_FLAG); break;
        default: return -1;
        }
        if (failed) return -2;
        *words++ = (uint16_t)length;
        *words++ = uart.dma_rx.remaining_cnt;
    }
    return 0;
}
