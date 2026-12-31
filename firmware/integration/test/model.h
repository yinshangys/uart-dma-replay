/* Deliberately incomplete interface model. No STM32 peripheral is accessed.
 * Names and event ordering matter here. Use real vendor headers in Cube. */
#ifndef UDR_MODEL_H
#define UDR_MODEL_H
#include <stdint.h>
#include <stddef.h>

#ifdef UDR_QEMU
/* The MPS2-AN386 model exposes a different IRQ table from STM32. */
enum { USART1_IRQn = 5, DMA2_Stream2_IRQn = 6 };
#else
enum { USART1_IRQn = 37, DMA1_Channel5_IRQn = 15, DMA2_Stream2_IRQn = 58 };
#endif
#define __NVIC_PRIO_BITS 4u
#ifdef UDR_QEMU
/* QEMU executes the real Cortex-M4 exception and priority machinery. */
#define W(a) (*(volatile uint32_t *)(uintptr_t)(a))
#define PRIO(n) (*(volatile uint8_t *)(uintptr_t)(0xe000e400u+(n)))
#define NVIC_GetPriority(n) (PRIO(n) >> 4u)
#define NVIC_GetPriorityGrouping() ((W(0xe000ed0cu) >> 8u) & 7u)
#define SET_BIT(base,n) (W((base)+((n)/32u)*4u)=1u<<((n)%32u))
#define NVIC_DisableIRQ(n) SET_BIT(0xe000e180u,n)
#define NVIC_EnableIRQ(n) SET_BIT(0xe000e100u,n)
#define NVIC_ClearPendingIRQ(n) SET_BIT(0xe000e280u,n)
#define NVIC_SetPendingIRQ(n) SET_BIT(0xe000e200u,n)
#define __DSB() __asm volatile("dsb" ::: "memory")
#define __ISB() __asm volatile("isb" ::: "memory")
#else
extern unsigned priority[64], enabled[64], pending[64], grouping;
#define NVIC_GetPriority(n) priority[n]
#define NVIC_GetPriorityGrouping() grouping
#define NVIC_DisableIRQ(n) (enabled[n]=0)
#define NVIC_EnableIRQ(n) (enabled[n]=1)
#define NVIC_ClearPendingIRQ(n) (pending[n]=0)
#define __DSB() ((void)0)
#define __ISB() ((void)0)
#endif

enum { UART_WORDLENGTH_8B = 8, UART_PARITY_NONE = 0, UART_MODE_RX = 2, UART_STOPBITS_1 = 1 };
enum { USART_CR1_UE = 1, USART_CR1_RE = 2, USART_CR1_IDLEIE = 4, USART_CR3_DMAR = 8, USART_CR3_EIE = 16 };
enum { USART_SR_PE=1, USART_SR_FE=2, USART_SR_NE=4, USART_SR_ORE=8 };
enum { HAL_UART_EVENT_UNUSED = 42, HAL_UART_RXEVENT_TC = 0, HAL_UART_RXEVENT_HT = 1, HAL_UART_RXEVENT_IDLE = 2 };
enum { HAL_UART_STATE_READY = 5, HAL_UART_STATE_BUSY_RX };
enum { HAL_UART_ERROR_PE = 1, HAL_UART_ERROR_NE = 2, HAL_UART_ERROR_FE = 4, HAL_UART_ERROR_ORE = 8, HAL_UART_ERROR_DMA = 16 };
enum { HAL_DMA_STATE_READY = 3, HAL_DMA_STATE_BUSY, HAL_DMA_STATE_ABORT, HAL_DMA_ERROR_NONE = 0, HAL_UNLOCKED = 0, HAL_LOCKED = 1 };
enum { DMA_PERIPH_TO_MEMORY = 0, DMA_CIRCULAR = 1, DMA_MINC_ENABLE = 1, DMA_PINC_DISABLE = 0,
       DMA_PDATAALIGN_BYTE = 0, DMA_MDATAALIGN_BYTE = 0, DMA_FIFOMODE_DISABLE = 0, DMA_CHANNEL_4 = 4u << 25 };

typedef enum { HAL_OK, HAL_ERROR, HAL_BUSY } HAL_StatusTypeDef;
typedef struct { unsigned CR1, CR3, DR, SR; } USART_TypeDef;
typedef struct {
    unsigned Direction, PeriphInc, MemInc, PeriphDataAlignment, MemDataAlignment, Mode;
#if defined(STM32F407xx)
    unsigned Channel, FIFOMode;
#endif
} DMA_InitTypeDef;
#if defined(STM32F103xB)
typedef struct { uintptr_t CMAR, CPAR; unsigned CCR, CNDTR; } DMA_Unit;
typedef struct { unsigned ISR, IFCR; } DMA_Bank;
enum { DMA_CCR_EN=1, DMA_CCR_CIRC=2, DMA_CCR_MINC=4, DMA_CCR_HTIE=8, DMA_CCR_TCIE=16, DMA_CCR_TEIE=32,
       DMA_CCR_PINC=64, DMA_CCR_PSIZE=128, DMA_CCR_MSIZE=256, DMA_CCR_MEM2MEM=512, DMA_CCR_DIR=1024 };
enum { DMA_ISR_HTIF5=16, DMA_ISR_TCIF5=32, DMA_ISR_TEIF5=64, DMA_IFCR_CGIF5=128 };
#define DMA1_Channel5 (&unit)
#define DMA1 (&bank)
#define IRQ_DMA DMA1_Channel5_IRQn
#define HT DMA_ISR_HTIF5
#define TC DMA_ISR_TCIF5
#define TE DMA_ISR_TEIF5
#define FLAGS bank.ISR
#define NDTR_VALUE unit.CNDTR
#define __HAL_DMA_GET_COUNTER(d) ((d)->Instance->CNDTR)
#define CONTROL unit.CCR
#define HT_BIT DMA_CCR_HTIE
#define MEM unit.CMAR
#else
typedef struct { uintptr_t M0AR, PAR; unsigned CR, NDTR, FCR; } DMA_Unit;
typedef struct { unsigned LISR, LIFCR; } DMA_Bank;
enum { DMA_SxCR_EN=1, DMA_SxCR_CIRC=2, DMA_SxCR_MINC=4, DMA_SxCR_HTIE=8, DMA_SxCR_TCIE=16,
       DMA_SxCR_TEIE=32, DMA_SxCR_DMEIE=64, DMA_SxCR_PINC=128, DMA_SxCR_PSIZE=256, DMA_SxCR_MSIZE=512,
       DMA_SxCR_DBM=1024, DMA_SxCR_DIR=2048, DMA_SxCR_CHSEL=7u<<25, DMA_SxFCR_DMDIS=4 };
enum { DMA_LISR_HTIF2=16, DMA_LISR_TCIF2=32, DMA_LISR_TEIF2=64, DMA_LISR_DMEIF2=128,
       DMA_LIFCR_CHTIF2=16, DMA_LIFCR_CTCIF2=32, DMA_LIFCR_CTEIF2=64, DMA_LIFCR_CDMEIF2=128, DMA_LIFCR_CFEIF2=256 };
#define DMA2_Stream2 (&unit)
#define DMA2 (&bank)
#define IRQ_DMA DMA2_Stream2_IRQn
#define HT DMA_LISR_HTIF2
#define TC DMA_LISR_TCIF2
#define TE DMA_LISR_DMEIF2
#define FLAGS bank.LISR
#define NDTR_VALUE unit.NDTR
#define __HAL_DMA_GET_COUNTER(d) ((d)->Instance->NDTR)
#define CONTROL unit.CR
#define HT_BIT DMA_SxCR_HTIE
#define MEM unit.M0AR
#endif
extern DMA_Bank bank;
extern DMA_Unit unit;
extern USART_TypeDef usart;
#define USART1 (&usart)
typedef struct {
    DMA_Unit *Instance;
    DMA_InitTypeDef Init;
    void *Parent;
    unsigned State, Lock, ErrorCode;
} DMA_HandleTypeDef;
typedef struct {
    USART_TypeDef *Instance;
    DMA_HandleTypeDef *hdmarx;
    struct { unsigned WordLength, Parity, StopBits, Mode; } Init;
    unsigned RxState, event, error;
} UART_HandleTypeDef;

static inline uint32_t HAL_UART_GetError(UART_HandleTypeDef *u) { return u->error; }
static inline uint32_t HAL_UARTEx_GetRxEventType(UART_HandleTypeDef *u) { return u->event; }
#define __HAL_UART_CLEAR_OREFLAG(u) ((u)->Instance->SR = 0, (u)->error = 0)
extern unsigned starts, aborts, stale, omit_ht, wrong_address, early, abort_busy, abort_failure;
extern DMA_HandleTypeDef dma;
extern UART_HandleTypeDef uart;
HAL_StatusTypeDef HAL_UARTEx_ReceiveToIdle_DMA(UART_HandleTypeDef *u, uint8_t *dst, uint16_t length);
HAL_StatusTypeDef HAL_UART_AbortReceive(UART_HandleTypeDef *u);
void model_init(void);
#endif
