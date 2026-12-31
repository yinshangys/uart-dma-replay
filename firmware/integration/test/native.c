/* Deterministic event injection on a host with no UART. */
#include "demo.h"
#include <setjmp.h>
void HAL_UARTEx_RxEventCallback(UART_HandleTypeDef *, uint16_t);
void HAL_UART_ErrorCallback(UART_HandleTypeDef *);
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define CHECK(x) do { if (!(x)) { fprintf(stderr,"line %u: %s\n",__LINE__,#x); exit(1); } } while (0)
static udr_cube rx;
static int worker, other;
static TaskHandle_t current;
static unsigned frames, seq[64], notices, value, last_wait;
unsigned yields;
static jmp_buf stopped;
static unsigned phase, events, resumes;
static udr_receiver retry_task;
static void simulate_retry(TickType_t ticks);
static void (*entry)(void *);
static udr_receiver *job;
TaskHandle_t xTaskCreateStatic(void (*task)(void *), const char *name, unsigned depth, void *arg,
                               UBaseType_t priority, StackType_t *stack, StaticTask_t *control) {
    CHECK(task && name && depth==384 && priority==2 && stack && control && arg);
    entry=task;
    job=arg;
    return &worker;
}
void vTaskSuspend(TaskHandle_t task) {
    CHECK(!task && job);
    longjmp(stopped,1);
}

TaskHandle_t xTaskGetCurrentTaskHandle(void) { return current; }
int xTaskNotifyFromISR(TaskHandle_t task, uint32_t bits, int mode, BaseType_t *wake) {
    CHECK(task == &worker && mode == eSetBits && *wake == pdFALSE);
    ++notices;
    value |= bits;
    *wake = pdTRUE;
    return pdTRUE;
}
int xTaskNotifyWait(uint32_t enter, uint32_t leave, uint32_t *out, TickType_t ticks) {
    CHECK(!enter && leave==UINT32_MAX);
    if (job==&retry_task && ticks) {
        simulate_retry(ticks);
    } else if (job && ticks) {
        CHECK(ticks==portMAX_DELAY && !value && udr_monitor.ready && ++phase<=2);
        if (phase==1) {
            uint8_t data[3]={0x00,0x7f,0xff};
            CHECK(udr_frame_encode(job->link.ring,128,575,data,3)==11);
            uart.event=HAL_UART_RXEVENT_IDLE;
            NDTR_VALUE=117;
            HAL_UARTEx_RxEventCallback(&uart,11);
        } else {
            CHECK(udr_monitor.last_seq==575 && udr_monitor.frames==1 && udr_monitor.payload_bytes==3);
            uart.error=HAL_UART_ERROR_ORE;
            HAL_UART_ErrorCallback(&uart);
        }
    }
    last_wait=ticks;
    *out=value;
    value=0;
    return *out ? pdTRUE : pdFALSE;
}

static void packet(void *ctx, const udr_packet *p) {
    CHECK(current==&worker && ctx==&rx && frames < 64 && p->length==24);
    seq[frames++]=p->seq;
}
static void reset(void) {
    model_init();
    memset(&rx,0,sizeof rx);
    current=&worker;
    frames=notices=value=last_wait=yields=0;
}
static void start(void) {
    CHECK(udr_cube_start(&rx,&uart,packet,&rx));
    CHECK(enabled[IRQ_DMA] && enabled[USART1_IRQn]);
    CHECK(starts==1 && !aborts);
}
static void push(unsigned event, unsigned count) {
    uart.event=event;
    NDTR_VALUE=count;
    udr_cube_event_isr(&rx,&uart);
}
static void frame(unsigned offset, unsigned id) {
    uint8_t bytes[24]={0};
    CHECK(udr_frame_encode(rx.ring+offset,32,(uint16_t)id,bytes,24)==32);
}
static void test_guards(void) {
    reset();
    CHECK(!udr_cube_start(NULL,&uart,packet,&rx));
    CHECK(!udr_cube_start(&rx,&uart,NULL,&rx));
    dma.Parent=NULL;
    CHECK(!udr_cube_start(&rx,&uart,packet,&rx));
    dma.Parent=&uart;
    priority[IRQ_DMA]=7;
    CHECK(!udr_cube_start(&rx,&uart,packet,&rx));
    priority[IRQ_DMA]=priority[USART1_IRQn]=4;
    CHECK(!udr_cube_start(&rx,&uart,packet,&rx));
    priority[IRQ_DMA]=priority[USART1_IRQn]=5;
    grouping=4;
    CHECK(!udr_cube_start(&rx,&uart,packet,&rx));
    grouping=3;
    dma.Init.Mode=0;
    CHECK(!udr_cube_start(&rx,&uart,packet,&rx));
    dma.Init.Mode=DMA_CIRCULAR;
    dma.State=HAL_DMA_STATE_BUSY;
    CHECK(!udr_cube_start(&rx,&uart,packet,&rx));
#if defined(STM32F407xx)
    dma.State=HAL_DMA_STATE_READY;
    dma.Init.Channel=0;
    CHECK(!udr_cube_start(&rx,&uart,packet,&rx));
#endif
    CHECK(!starts && !aborts);
    unsigned *inject[]={&stale,&omit_ht,&wrong_address,&early};
    for(unsigned i=0;i<4;++i){
        reset();
        *inject[i]=1;
        CHECK(!udr_cube_start(&rx,&uart,packet,&rx));
        CHECK(starts==1 && aborts==1 && !enabled[IRQ_DMA] && !enabled[USART1_IRQn]);
        CHECK(!rx.owner && !rx.uart);
    }
    reset(); start();
    CHECK(!udr_cube_start(&rx,&uart,packet,&rx));
    UART_HandleTypeDef stranger=uart;
    udr_cube_event_isr(&rx,&stranger);
    udr_cube_error_isr(&rx,&stranger);
    CHECK(!notices && !rx.port.fault.incidents);
    current=&other;
    CHECK(udr_cube_service(&rx,42)==UDR_RX_WRONG_TASK);
    CHECK(udr_cube_recover(&rx)==-1);
}
static void test_tail(void) {
    reset(); start();
    for(unsigned i=0;i<4;++i) frame(i*32,i);
    push(HAL_UART_RXEVENT_IDLE,128-30);
    CHECK(udr_cube_service(&rx,42)==UDR_RX_DATA && !frames && rx.port.output.bytes==30);
    push(HAL_UART_RXEVENT_IDLE,128-63);
    CHECK(udr_cube_service(&rx,42)==UDR_RX_DATA && frames==1);
    FLAGS=HT;
    push(HAL_UART_RXEVENT_IDLE,64); /* UART before DMA */
    CHECK(notices==2 && rx.port.input.accepted==63);
    FLAGS=0;
    push(HAL_UART_RXEVENT_HT,63); /* one byte beyond the boundary */
    push(HAL_UART_RXEVENT_IDLE,63); /* duplicate position */
    CHECK(notices==3 && rx.port.input.accepted==65);
    push(HAL_UART_RXEVENT_TC,0);
    push(HAL_UART_RXEVENT_IDLE,128);
    CHECK(notices==4 && yields==4 && rx.port.input.idle_noops==2);
    CHECK(udr_cube_service(&rx,42)==UDR_RX_DATA && last_wait==0);
    CHECK(udr_cube_service(&rx,42)==UDR_RX_DATA && last_wait==0); /* notifications merged */
    CHECK(udr_cube_service(&rx,42)==0 && last_wait==42);
    CHECK(frames==4 && rx.port.output.bytes==128 && !rx.port.output.gaps);
    for(unsigned i=0;i<4;++i) CHECK(seq[i]==i);
}
static void test_restart(void) {
    reset(); start();
    frame(0,30); push(HAL_UART_RXEVENT_IDLE,96); /* frame still in FIFO */
    uart.error=HAL_UART_ERROR_ORE;
    udr_cube_error_isr(&rx,&uart);
    uart.error=HAL_UART_ERROR_FE|HAL_UART_ERROR_NE;
    udr_cube_error_isr(&rx,&uart);
    CHECK(rx.port.fault.incidents==1);
    CHECK(rx.port.fault.causes==(UDR_FAULT_ORE|UDR_FAULT_FE|UDR_FAULT_NE));
    push(HAL_UART_RXEVENT_HT,64);
    CHECK(rx.port.input.accepted==32 && value==(UDR_RX_ERROR|UDR_RX_DATA));
    abort_busy=1;
    CHECK(udr_cube_recover(&rx)==UDR_RX_BLOCKED);
    CHECK(!enabled[IRQ_DMA] && !enabled[USART1_IRQn]);
    abort_busy=0;
    pending[IRQ_DMA]=pending[USART1_IRQn]=1;
    CHECK(udr_cube_recover(&rx)==UDR_RX_RUNNING);
    CHECK(!pending[IRQ_DMA] && !pending[USART1_IRQn]);
    CHECK(enabled[IRQ_DMA] && enabled[USART1_IRQn] && starts==2);
    frame(0,40); frame(32,41);
    push(HAL_UART_RXEVENT_HT,64);
    CHECK(udr_cube_service(&rx,42)==UDR_RX_DATA && seq[0]==30);
    CHECK(udr_cube_service(&rx,42)==UDR_RX_DATA && seq[1]==41);
    CHECK(frames==2 && rx.port.output.gaps==1 && rx.port.fault.restarts==1);
    CHECK(udr_cube_recover(&rx)==-1);
}
/* HAL may dispatch HT and then TC from the same IRQ. It has only cleared
 * HT at the first callback. At the second callback NDTR can be zero,
 * reloaded, or already one byte into the new lap. */
static void test_coalesced_boundaries(void) {
    const unsigned samples[] = {0, 128, 127};
    for (unsigned i = 0; i < sizeof samples / sizeof samples[0]; ++i) {
        reset(); start();
        frame(0,30);
        push(HAL_UART_RXEVENT_IDLE,96); /* known good, still in the queue */
        FLAGS=TC;
        push(HAL_UART_RXEVENT_HT,128);
        CHECK(rx.port.input.window_gaps==1 && rx.port.input.accepted==32);
        FLAGS=0;
        frame(0,40); frame(32,41);
        push(HAL_UART_RXEVENT_TC,samples[i]);
        CHECK(rx.port.input.window_gaps==2 && rx.port.input.accepted==32);
        CHECK(rx.port.queue.pending==UDR_GAP_DMA && rx.port.queue.window.expected==UDR_WINDOW_HT);
        CHECK(notices==3 && value==(UDR_RX_DATA|UDR_RX_LOSS));
        CHECK(udr_cube_service(&rx,42)==(UDR_RX_DATA|UDR_RX_LOSS));
        CHECK(frames==1 && seq[0]==30 && !rx.port.output.gaps);
        push(HAL_UART_RXEVENT_HT,64);
        CHECK(udr_cube_service(&rx,42)==UDR_RX_DATA);
        CHECK(frames==2 && seq[1]==41 && rx.port.output.gaps==1);
        CHECK(!rx.port.queue.pending && rx.port.input.accepted==96u-(samples[i]==127u));
        CHECK(udr_cube_service(&rx,42)==0 && last_wait==42);
    }
}
static void test_loss_and_fault(void) {
    reset(); start();
    FLAGS=TC;
    push(HAL_UART_RXEVENT_HT,128);
    CHECK(udr_cube_service(&rx,42)==UDR_RX_LOSS && rx.port.input.window_gaps==1);
    FLAGS=0;
    for(unsigned i=0;i<9;++i)
        push(i%2 ? HAL_UART_RXEVENT_TC : HAL_UART_RXEVENT_HT,i%2 ? 128 : 64);
    CHECK(rx.port.input.fifo_refusals==1 && rx.port.input.peak_slots==512);
    CHECK(udr_cube_service(&rx,42)==(UDR_RX_LOSS|UDR_RX_DATA));
    reset(); start();
    usart.SR=USART_SR_ORE; /* UART pending, DMA handler first */
    push(HAL_UART_RXEVENT_HT,64);
    CHECK(rx.port.fault.causes==UDR_FAULT_ORE && !rx.port.input.accepted);
#if defined(STM32F407xx)
    dma.State=HAL_DMA_STATE_ABORT;
    CHECK(udr_cube_recover(&rx)==UDR_RX_BLOCKED && !aborts && enabled[IRQ_DMA]);
    dma.State=HAL_DMA_STATE_READY;
#endif
    CHECK(udr_cube_recover(&rx)==UDR_RX_RUNNING);
    reset(); start();
    FLAGS=TE|HT;
    push(HAL_UART_RXEVENT_IDLE,64);
    CHECK(rx.port.fault.causes==UDR_FAULT_DMA && !rx.port.input.accepted);
    CHECK(udr_cube_service(&rx,42)==UDR_RX_ERROR);
    abort_busy=1;
    CHECK(udr_cube_recover(&rx)==UDR_RX_BLOCKED);
    CHECK(udr_cube_recover(&rx)==UDR_RX_BLOCKED);
    CHECK(udr_cube_recover(&rx)==UDR_RX_LATCHED);
    CHECK(udr_cube_recover(&rx)==-1 && aborts==3 && starts==1);
    reset(); start();
    push(HAL_UART_RXEVENT_HT,129);
    CHECK(udr_cube_service(&rx,42)==UDR_RX_ERROR);
    abort_failure=1;
    CHECK(udr_cube_recover(&rx)==UDR_RX_LATCHED && !enabled[IRQ_DMA]);
    reset(); start();
    push(HAL_UART_EVENT_UNUSED,3);
    CHECK(udr_cube_service(&rx,42)==UDR_RX_ERROR);
}
/* Exercise the actual consumer and its retry wait. Interrupt the delivery
 * callback with a rejected window followed by ORE before it can return. */
static void interrupted(void *ctx, const udr_packet *p) {
    CHECK(ctx==job && p->seq==70 && ++frames==1);
    FLAGS=TC;
    uart.event=HAL_UART_RXEVENT_HT;
    NDTR_VALUE=128;
    udr_cube_event_isr(&job->link,&uart);
    FLAGS=0;
    uart.error=HAL_UART_ERROR_ORE;
    udr_cube_error_isr(&job->link,&uart);
    CHECK(value==(UDR_RX_LOSS|UDR_RX_ERROR));
    abort_busy=1;
}
static int pause_link(void *ctx) { CHECK(ctx==job); return 1; }
static void resume_link(void *ctx) { CHECK(ctx==job); ++resumes; }
static void on_event(void *ctx, unsigned flags) {
    CHECK(ctx==job && ++events==1);
    CHECK(flags==(UDR_RX_DATA|UDR_RX_LOSS|UDR_RX_ERROR));
}
static void simulate_retry(TickType_t ticks) {
    CHECK(!value && ++phase<=3);
    if (phase==1) {
        uint8_t bytes[24]={0};
        CHECK(ticks==portMAX_DELAY && resumes==1);
        CHECK(udr_frame_encode(job->link.ring,32,70,bytes,24)==32);
        uart.event=HAL_UART_RXEVENT_IDLE;
        NDTR_VALUE=96;
        udr_cube_event_isr(&job->link,&uart);
    } else if (phase==2) {
        CHECK(ticks==2 && events==1 && aborts==1 && resumes==1);
        abort_busy=0;
    } else {
        CHECK(ticks==portMAX_DELAY && events==1 && aborts==2 && resumes==2);
        CHECK(job->link.port.fault.restarts==1 && notices==3 && frames==1);
        longjmp(stopped,1);
    }
}
static void test_loss_during_delivery(void) {
    reset();
    const udr_receiver_io io={&retry_task,interrupted,pause_link,resume_link,on_event};
    CHECK(udr_receiver_create(&retry_task,&uart,&io,2));
    if (setjmp(stopped)==0) {
        entry(job);
        CHECK(0);
    }
    CHECK(phase==3);
    phase=0;
    job=NULL;
}
static void test_one_way_app(void) {
    reset();
    CHECK(udr_demo_create(&uart) && entry && job);
    CHECK(!udr_demo_create(&uart));
    if (setjmp(stopped)==0) {
        entry(job);
        CHECK(0);
    }
    CHECK(phase==2 && !udr_monitor.ready && udr_monitor.stopped && starts==1);
    CHECK(!aborts && job->link.port.fault.state==UDR_RX_BLOCKED);
}
int main(void) {
    test_guards(); test_tail(); test_restart(); test_coalesced_boundaries();
    test_loss_and_fault(); test_loss_during_delivery(); test_one_way_app();
    puts("Cube event, task and recovery tests passed");
    return 0;
}
