/* The HAL is the sole IRQ flag owner. Only recovery clears stale flags, with
 * the two dedicated IRQs masked, RX stopped and the remote sender paused. */
#include "cube_rx.h"

_Static_assert(configMAX_SYSCALL_INTERRUPT_PRIORITY != 0, "invalid syscall priority");
#if !configUSE_TASK_NOTIFICATIONS || !INCLUDE_xTaskGetCurrentTaskHandle
#error "Enable task notifications and xTaskGetCurrentTaskHandle"
#endif

#if defined(STM32F103xB)
#define RX_DMA              DMA1_Channel5
#define RX_IRQn             DMA1_Channel5_IRQn
#define RX_CTRL             (RX_DMA->CCR)
#define RX_BUFFER           (RX_DMA->CMAR)
#define RX_SOURCE           (RX_DMA->CPAR)
#define RX_ENABLE           DMA_CCR_EN
#define RX_REQUIRED         (DMA_CCR_EN | DMA_CCR_CIRC | DMA_CCR_MINC | DMA_CCR_HTIE | DMA_CCR_TCIE | DMA_CCR_TEIE)
#define RX_FORBIDDEN        (DMA_CCR_PINC | DMA_CCR_PSIZE | DMA_CCR_MSIZE | DMA_CCR_MEM2MEM | DMA_CCR_DIR)
#define RX_FLAGS            (DMA1->ISR)
#define RX_BOUNDARY         (DMA_ISR_HTIF5 | DMA_ISR_TCIF5)
#define RX_FAILURE          DMA_ISR_TEIF5
#define RX_CLEAR()          (DMA1->IFCR = DMA_IFCR_CGIF5)
#else
#define RX_DMA              DMA2_Stream2
#define RX_IRQn             DMA2_Stream2_IRQn
#define RX_CTRL             (RX_DMA->CR)
#define RX_BUFFER           (RX_DMA->M0AR)
#define RX_SOURCE           (RX_DMA->PAR)
#define RX_ENABLE           DMA_SxCR_EN
#define RX_REQUIRED         (DMA_SxCR_EN | DMA_SxCR_CIRC | DMA_SxCR_MINC | DMA_SxCR_HTIE | DMA_SxCR_TCIE | DMA_SxCR_TEIE | DMA_SxCR_DMEIE)
#define RX_FORBIDDEN        (DMA_SxCR_PINC | DMA_SxCR_PSIZE | DMA_SxCR_MSIZE | DMA_SxCR_DBM | DMA_SxCR_DIR)
#define RX_FLAGS            (DMA2->LISR)
#define RX_BOUNDARY         (DMA_LISR_HTIF2 | DMA_LISR_TCIF2)
#define RX_FAILURE          (DMA_LISR_TEIF2 | DMA_LISR_DMEIF2)
#define RX_CLEAR()          (DMA2->LIFCR = DMA_LIFCR_CHTIF2 | DMA_LIFCR_CTCIF2 | DMA_LIFCR_CTEIF2 | DMA_LIFCR_CDMEIF2 | DMA_LIFCR_CFEIF2)
#endif

/* CubeMX configures the two vectors. Do not change global interrupt masks
 * or stop the time base used by HAL_UART_AbortReceive(). */
static void mask_rx(void) {
    NVIC_DisableIRQ(USART1_IRQn);
    NVIC_DisableIRQ(RX_IRQn);
    __DSB();
    __ISB();
}

static void unmask_rx(void) {
    __DSB();
    NVIC_EnableIRQ(RX_IRQn);
    NVIC_EnableIRQ(USART1_IRQn);
}

static int compatible(UART_HandleTypeDef *u) {
    if (!u || u->Instance != USART1 || !u->hdmarx || u->hdmarx->Instance != RX_DMA ||
        u->hdmarx->Parent != u || u->Init.WordLength != UART_WORDLENGTH_8B ||
        u->Init.Parity != UART_PARITY_NONE || u->Init.StopBits != UART_STOPBITS_1 ||
        !(u->Init.Mode & UART_MODE_RX)) return 0;
    const DMA_InitTypeDef *d = &u->hdmarx->Init;
#if defined(STM32F407xx)
    if (d->FIFOMode != DMA_FIFOMODE_DISABLE || d->Channel != DMA_CHANNEL_4) return 0;
#endif
    if (d->Direction != DMA_PERIPH_TO_MEMORY || d->Mode != DMA_CIRCULAR ||
        d->MemInc != DMA_MINC_ENABLE || d->PeriphInc != DMA_PINC_DISABLE ||
        d->MemDataAlignment != DMA_MDATAALIGN_BYTE ||
        d->PeriphDataAlignment != DMA_PDATAALIGN_BYTE) return 0;
    uint32_t prio = NVIC_GetPriority(RX_IRQn);
    return NVIC_GetPriorityGrouping() <= 7u - __NVIC_PRIO_BITS &&
           prio == NVIC_GetPriority(USART1_IRQn) &&
           (prio << (8u - __NVIC_PRIO_BITS)) >= configMAX_SYSCALL_INTERRUPT_PRIORITY;
}

static unsigned faults(UART_HandleTypeDef *u, uint32_t dma_flags) {
    unsigned code = HAL_UART_GetError(u), cause = 0;
    /* A DMA IRQ can win arbitration over an already pending UART IRQ.
     * Observe SR as well as HAL's error latch. Never read DR in a callback. */
    uint32_t sr = u->Instance->SR;
    if ((code & HAL_UART_ERROR_PE)  || (sr & USART_SR_PE))  cause |= UDR_FAULT_PE;
    if ((code & HAL_UART_ERROR_FE)  || (sr & USART_SR_FE))  cause |= UDR_FAULT_FE;
    if ((code & HAL_UART_ERROR_NE)  || (sr & USART_SR_NE))  cause |= UDR_FAULT_NE;
    if ((code & HAL_UART_ERROR_ORE) || (sr & USART_SR_ORE)) cause |= UDR_FAULT_ORE;
    if (code & HAL_UART_ERROR_DMA || u->hdmarx->ErrorCode != HAL_DMA_ERROR_NONE ||
        dma_flags & RX_FAILURE) cause |= UDR_FAULT_DMA;
    return code && !cause ? UDR_FAULT_LINE : cause;
}

static int ready(UART_HandleTypeDef *u) {
    DMA_HandleTypeDef *d = u->hdmarx;
    return u->RxState == HAL_UART_STATE_READY && d->State == HAL_DMA_STATE_READY &&
           d->Lock == HAL_UNLOCKED && !(RX_CTRL & RX_ENABLE);
}

static int armed(udr_cube *rx) {
    UART_HandleTypeDef *u = rx->uart;
    unsigned uart = USART_CR1_UE | USART_CR1_RE | USART_CR1_IDLEIE;
#if defined(STM32F407xx)
    if ((RX_CTRL & DMA_SxCR_CHSEL) != DMA_CHANNEL_4 ||
        (RX_DMA->FCR & DMA_SxFCR_DMDIS)) return 0;
#endif
    return u->RxState == HAL_UART_STATE_BUSY_RX && u->hdmarx->State == HAL_DMA_STATE_BUSY &&
           (RX_CTRL & (RX_REQUIRED | RX_FORBIDDEN)) == RX_REQUIRED &&
           RX_BUFFER == (uintptr_t)rx->ring && RX_SOURCE == (uintptr_t)&USART1->DR &&
           (USART1->CR1 & uart) == uart &&
           (USART1->CR3 & (USART_CR3_DMAR | USART_CR3_EIE)) == (USART_CR3_DMAR | USART_CR3_EIE) &&
           !faults(u, RX_FLAGS) && !(RX_FLAGS & RX_BOUNDARY) &&
           __HAL_DMA_GET_COUNTER(u->hdmarx) == sizeof rx->ring;
}

/* Called only while paused, after checking ownership and a stopped DMA. */
static int start_quiet(udr_cube *rx) {
    UART_HandleTypeDef *u = rx->uart;
    if (!ready(u)) return 0;
    RX_CLEAR();
    __HAL_UART_CLEAR_OREFLAG(u);
    NVIC_ClearPendingIRQ(USART1_IRQn);
    NVIC_ClearPendingIRQ(RX_IRQn);
    HAL_StatusTypeDef rc = HAL_UARTEx_ReceiveToIdle_DMA(u, rx->ring, sizeof rx->ring);
    if (rc == HAL_OK && armed(rx)) return 1;
    /* HAL_OK alone can hide an unsuccessful DMA start. Never abort a busy
     * start belonging to somebody else. This binding requires exclusive RX. */
    if (rc == HAL_BUSY) return 0;
    return HAL_UART_AbortReceive(u) == HAL_OK ? 0 : -1;
}

int udr_cube_start(udr_cube *rx, UART_HandleTypeDef *uart, udr_delivery deliver, void *ctx) {
    if (!rx || rx->owner || !deliver || !compatible(uart) || !ready(uart)) return 0;
    TaskHandle_t task = xTaskGetCurrentTaskHandle();
    if (!task) return 0;
    udr_port_config c = {
        .ring = rx->ring, .ring_bytes = sizeof rx->ring,
        .slots = rx->slots, .slot_count = sizeof rx->slots / sizeof rx->slots[0],
        .max_payload = UDR_FRAME_MAX_PAYLOAD, .retry_limit = 3,
        .deliver = deliver, .ctx = ctx
    };
    if (!udr_port_init(&rx->port, &c)) return 0;
    mask_rx();
    rx->owner = task;
    rx->uart = uart;
    atomic_init(&rx->blocked, 1);
    if (start_quiet(rx) != 1) {
        rx->uart = NULL;
        rx->owner = NULL;
        return 0; /* leave masked, caller handles cleanup */
    }
    atomic_store_explicit(&rx->blocked, 0, memory_order_release);
    unmask_rx();
    return 1;
}

static void notify(udr_cube *rx, unsigned events) {
    BaseType_t wake = pdFALSE;
    (void)xTaskNotifyFromISR(rx->owner, events, eSetBits, &wake);
    portYIELD_FROM_ISR(wake);
}

static void signal_fault(udr_cube *rx, unsigned reason) {
    udr_port_fault(&rx->port, reason);
    atomic_store_explicit(&rx->blocked, 1, memory_order_release);
    notify(rx, UDR_RX_ERROR);
}

void udr_cube_error_isr(udr_cube *rx, UART_HandleTypeDef *u) {
    if (!rx || !u || rx->uart != u) return;
    unsigned cause = faults(u, RX_FLAGS);
    signal_fault(rx, cause ? cause : UDR_FAULT_LINE);
}

void udr_cube_event_isr(udr_cube *rx, UART_HandleTypeDef *u) {
    if (!rx || !u || rx->uart != u ||
        atomic_load_explicit(&rx->blocked, memory_order_acquire)) return;
    unsigned event = 0;
    switch (HAL_UARTEx_GetRxEventType(u)) {
    case HAL_UART_RXEVENT_IDLE: event = UDR_PORT_IDLE; break;
    case HAL_UART_RXEVENT_HT:   event = UDR_WINDOW_HT; break;
    case HAL_UART_RXEVENT_TC:   event = UDR_WINDOW_TC; break;
    }
    /* A boundary may become pending while IDLE samples the counter. Let
     * its HAL callback own that span. Never split coalesced boundaries. */
    uint32_t flags = RX_FLAGS;
    unsigned ndtr = __HAL_DMA_GET_COUNTER(u->hdmarx);
    flags |= RX_FLAGS;
    unsigned cause = faults(u, flags);
    if (cause) { signal_fault(rx, cause); return; }
    if (event && (flags & RX_BOUNDARY)) {
        if (event == UDR_PORT_IDLE) return;
        event = UDR_WINDOW_HT | UDR_WINDOW_TC;
    }
    udr_input value = udr_port_irq(&rx->port, event, ndtr);
    if (value == UDR_HALTED) {
        atomic_store_explicit(&rx->blocked, 1, memory_order_release);
        notify(rx, UDR_RX_ERROR);
    } else if (value != UDR_NO_DATA) {
        notify(rx, value == UDR_ADMITTED ? UDR_RX_DATA : UDR_RX_LOSS);
    }
}

static int owner(udr_cube *rx) {
    return rx && rx->owner && rx->owner == xTaskGetCurrentTaskHandle();
}

unsigned udr_cube_service(udr_cube *rx, TickType_t wait) {
    if (!owner(rx)) return UDR_RX_WRONG_TASK;
    udr_recovery *q = &rx->port.queue;
    /* Notifications can coalesce. Never sleep with unread data or a fault.
     * Pending notifications survive the interval between testing and waiting. */
    if (atomic_load_explicit(&q->produced, memory_order_acquire) !=
        atomic_load_explicit(&q->consumed, memory_order_relaxed) ||
        atomic_load_explicit(&rx->blocked, memory_order_acquire)) wait = 0;
    uint32_t events = 0;
    if (xTaskNotifyWait(0, UINT32_MAX, &events, wait) != pdTRUE) events = 0;
    unsigned result = events & UDR_RX_LOSS;
    if (udr_port_drain(&rx->port, rx->scratch, sizeof rx->scratch / sizeof rx->scratch[0]))
        result |= UDR_RX_DATA;
    if (atomic_load_explicit(&rx->blocked, memory_order_acquire)) {
        /* A loss followed by a fault may have interrupted drain/deliver.
         * Admission is blocked now. Collect those notices before recovery
         * waits on this slot, and report LOSS only once for this batch. */
        if (xTaskNotifyWait(0, UINT32_MAX, &events, 0) == pdTRUE)
            result |= events & UDR_RX_LOSS;
        result |= UDR_RX_ERROR;
    }
    return result;
}

int udr_cube_recover(udr_cube *rx) {
    if (!owner(rx) || !atomic_load_explicit(&rx->blocked, memory_order_acquire)) return -1;
    mask_rx();
    udr_port *p = &rx->port;
    if (p->fault.state != UDR_RX_BLOCKED) return -1;
#if defined(STM32F407xx)
    if (rx->uart->hdmarx->State == HAL_DMA_STATE_ABORT) {
        /* An asynchronous HAL abort still owns the DMA stream. Keep the
         * producer blocked but allow its interrupt to finish the abort. */
        unsigned pending = udr_port_rearm(p, 0, 0);
        unmask_rx();
        return (int)pending;
    }
#endif
    HAL_StatusTypeDef stopped = HAL_UART_AbortReceive(rx->uart);
    int ok = stopped == HAL_OK ? start_quiet(rx) : stopped == HAL_BUSY ? 0 : -1;
    unsigned ndtr = ok == 1 ? __HAL_DMA_GET_COUNTER(rx->uart->hdmarx) : 0;
    if (ok == 1 && ndtr != sizeof rx->ring)
        ok = HAL_UART_AbortReceive(rx->uart) == HAL_OK ? 0 : -1;
    unsigned state = udr_port_rearm(p, ok, ndtr);
    if (state == UDR_RX_RUNNING) {
        atomic_store_explicit(&rx->blocked, 0, memory_order_release);
        unmask_rx();
    }
    return (int)state;
}
