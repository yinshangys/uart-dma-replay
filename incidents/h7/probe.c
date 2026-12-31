/* Narrow host fixture for a NORMAL-mode IDLE interrupt, H7 issue 120.
 * H7 C source is extracted only after verification. CR flags here are
 * disjoint tokens, not register addresses or cycle-accurate timing. */
#include "rx.h"
#include <stddef.h>

typedef struct { uint32_t CR, FCR; } DMA_Stream_TypeDef;
typedef struct { uint32_t CR1, CR3; } UART_Regs;
typedef struct { uint32_t IFCR; } DMA_Base_Registers, BDMA_Base_Registers;
typedef struct { uint32_t CCR, CFR, RGCR, RGCFR; } BDMA_Channel_TypeDef;
typedef struct DMA_HandleTypeDef DMA_HandleTypeDef;
typedef void (*Callback)(DMA_HandleTypeDef *);
struct DMA_HandleTypeDef {
    DMA_Stream_TypeDef *Instance;
    void *Parent;
    struct { uint32_t Mode; } Init;
    uint32_t State, ErrorCode, StreamIndex, remaining;
    DMA_Base_Registers *StreamBaseAddress;
    Callback XferCpltCallback, XferM1CpltCallback, XferHalfCpltCallback;
    Callback XferM1HalfCpltCallback, XferAbortCallback;
    /* Unused BDMA and DMAMUX declarations for the complete Abort function. */
    BDMA_Channel_TypeDef *DMAmuxChannel, *DMAmuxChannelStatus;
    BDMA_Channel_TypeDef *DMAmuxRequestGen, *DMAmuxRequestGenStatus;
    uint32_t DMAmuxChannelStatusMask, DMAmuxRequestGenStatusMask;
};
typedef struct {
    UART_Regs *Instance;
    DMA_HandleTypeDef *hdmarx;
    uint16_t RxXferSize, RxXferCount, RxState, ReceptionType, RxEventType;
} UART_HandleTypeDef;
typedef enum { HAL_OK, HAL_ERROR } HAL_StatusTypeDef;
enum {
    HAL_UART_RXEVENT_TC = RX_TC, HAL_UART_RXEVENT_IDLE = RX_IDLE,
    HAL_UART_RECEPTION_TOIDLE = 1, HAL_UART_RECEPTION_STANDARD = 0,
    HAL_UART_STATE_READY = 0, DMA_CIRCULAR = 1,
    USART_CR3_DMAR = 1, USART_CR3_EIE = 2, USART_CR1_PEIE = 4, USART_CR1_IDLEIE = 8,
    HAL_DMA_STATE_READY, HAL_DMA_STATE_BUSY, HAL_DMA_STATE_ABORT, HAL_DMA_STATE_ERROR,
    HAL_DMA_ERROR_NO_XFER, HAL_DMA_ERROR_TIMEOUT, HAL_TIMEOUT_DMA_ABORT = 5,
    DMA_SxCR_EN = 1, DMA_IT_TC = 2, DMA_IT_TE = 4, DMA_IT_DME = 8,
    DMA_IT_HT = 16, DMA_IT_FE = 1, DMA_SxCR_CIRC = 32, DMA_SxCR_CT = 64,
    DMA_SxCR_DBM = 128, DMA_FLAG_TCIF0_4 = 32,
    BDMA_CCR_TCIE = 1, BDMA_CCR_HTIE = 2, BDMA_CCR_TEIE = 4, BDMA_IFCR_CGIF0 = 1,
    DMAMUX_CxCR_SOIE = 1, DMAMUX_RGxCR_OIE = 1
};
#define __IO volatile
#define HAL_GetTick() (ticks++)
#define __HAL_UNLOCK(p) ((void)(p))
#define USE_HAL_UART_REGISTER_CALLBACKS 0
#define IS_DMA_STREAM_INSTANCE(p) 1U
#define IS_DMA_DMAMUX_ALL_INSTANCE(p) 0U
#define HAL_IS_BIT_SET(r,m) (((r) & (m)) != 0U)
#define ATOMIC_CLEAR_BIT(r,m) ((r) &= ~(uint32_t)(m))
#define __HAL_DMA_GET_COUNTER(p) ((p)->remaining)
#define __HAL_DMA_GET_IT_SOURCE(p,m) ((p)->Instance->CR & (m))
#define __HAL_DMA_DISABLE(p) disable_stream(p)

enum { SILENT, DEFER, PREEMPT };
typedef struct {
    uint32_t stops, before, enabled, nested, after, complete, idle, size;
} Observation;
static Observation observed;
static uint32_t ticks, policy;

static void disable_stream(DMA_HandleTypeDef *dma);
static void HAL_UART_RxCpltCallback(UART_HandleTypeDef *u)
{
    if (u->RxEventType == RX_TC) observed.complete++;
}
static void HAL_UARTEx_RxEventCallback(UART_HandleTypeDef *u, uint16_t n)
{
    if (u->RxEventType == RX_IDLE) observed.idle++;
    observed.size = n;
}

/* The pinned HAL_DMA_Abort compares DMAmuxRequestGen to 0U. Some GCC
 * versions diagnose this null pointer constant. Keep the warning visible
 * without editing the extracted HAL or relaxing checks on the fixture. */
#if defined(__GNUC__) && !defined(__clang__) && __GNUC__ >= 7
#pragma GCC diagnostic push
#pragma GCC diagnostic warning "-Wpointer-compare"
#endif
#include "branches.inc"
#if defined(__GNUC__) && !defined(__clang__) && __GNUC__ >= 7
#pragma GCC diagnostic pop
#endif

static void disable_stream(DMA_HandleTypeDef *dma)
{
    UART_HandleTypeDef *u = dma->Parent;
    observed.stops++;
    observed.before = u->RxXferCount;
    observed.enabled = (dma->Instance->CR & DMA_IT_TC) != 0U;
    dma->Instance->CR &= ~(uint32_t)DMA_SxCR_EN;
    /* This is the only injected scheduling window. Never write RxXferCount
     * here. The upstream IRQ dispatch and UART callback own the effect. */
    if (policy == PREEMPT && observed.enabled) {
        observed.nested++;
        dispatch_tc(dma, DMA_FLAG_TCIF0_4 << dma->StreamIndex);
    }
    observed.after = u->RxXferCount;
}

API int h7_idle(uint16_t capacity, uint16_t arrived, uint32_t route, Observation *out)
{
    if (!out || !arrived || arrived >= capacity || route > PREEMPT) return -1;
    observed = (Observation){0};
    ticks = 0;
    policy = route;
    DMA_Base_Registers flags = {0};
    DMA_Stream_TypeDef stream = { .CR = DMA_SxCR_EN | DMA_IT_TC | DMA_IT_TE };
    UART_Regs regs = { .CR1 = USART_CR1_IDLEIE, .CR3 = USART_CR3_DMAR };
    DMA_HandleTypeDef dma = {
        .Instance = &stream, .State = HAL_DMA_STATE_BUSY,
        .StreamBaseAddress = &flags, .XferCpltCallback = UART_DMAReceiveCplt,
        .remaining = (uint32_t)(capacity - arrived)
    };
    UART_HandleTypeDef uart = {
        .Instance = &regs, .hdmarx = &dma, .RxXferSize = capacity, .RxXferCount = capacity,
        .ReceptionType = HAL_UART_RECEPTION_TOIDLE
    };
    dma.Parent = &uart;
    idle_dma(&uart);
    if (route == DEFER && observed.enabled) {
        /* A pending interrupt serviced after return sees the cleared TC flag. */
        dispatch_tc(&dma, DMA_FLAG_TCIF0_4 & ~flags.IFCR);
    }
    *out = observed;
    return (dma.State != HAL_DMA_STATE_READY || (stream.CR & DMA_IT_TC) != 0U ||
            !(flags.IFCR & DMA_FLAG_TCIF0_4)) ? -2 : 0;
}
