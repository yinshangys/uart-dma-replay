/* Actual Cortex-M4 FreeRTOS kernel, NVIC, task wakeup and application.
 * UART/DMA registers and stimuli are a software model. No host serial I/O. */
#include "receiver.h"

static udr_receiver worker;
#define app worker.link
static StaticTask_t control;
static StackType_t stack[384];
static volatile unsigned paused, releases, lost;
static volatile unsigned irq_count, services, nframes, ids[6];
#define REPORT ((volatile unsigned *)0x20000000u)
static void finish(unsigned error) __attribute__((noreturn));
static void finish(unsigned error) {
    __asm volatile("cpsid i" ::: "memory");
    REPORT[1]=error;
    REPORT[2]=irq_count;
    REPORT[3]=services;
    REPORT[4]=app.port.output.bytes;
    REPORT[5]=app.port.output.frames;
    REPORT[6]=app.port.output.gaps;
    REPORT[7]=app.port.fault.restarts;
    REPORT[0]=error ? 0xbad00001u : 0x50415353u;
    for (;;) __asm volatile("nop");
}
#define VERIFY(x) do { if (!(x)) finish(__LINE__); } while (0)
void udr_assert(unsigned line) { finish(10000+line); }
void vApplicationStackOverflowHook(TaskHandle_t t, char *s) { (void)t; (void)s; finish(20000); }
static void trap(void) { finish(30000); }

static void irq(void) {
    ++irq_count;
    if (uart.error) udr_cube_error_isr(&app,&uart);
    else udr_cube_event_isr(&app,&uart);
}
static void receive(void *ctx, const udr_packet *p) {
    VERIFY(ctx==&app && xTaskGetCurrentTaskHandle()==app.owner && nframes<6 && p->length==24);
    ids[nframes]=p->seq;
    ++nframes;
}
static int pause_sender(void *ctx) {
    VERIFY(ctx==&app && !paused);
    paused=1;
    return 1;
}
static void resume_sender(void *ctx) {
    VERIFY(ctx==&app && paused && app.port.fault.state==UDR_RX_RUNNING);
    ++releases;
    paused=0;
}
static void on_event(void *ctx, unsigned flags) {
    VERIFY(ctx==&app && !paused && xTaskGetCurrentTaskHandle()==app.owner);
    VERIFY(flags==UDR_RX_DATA || flags==UDR_RX_ERROR);
    ++services;
    if (flags==UDR_RX_ERROR) ++lost;
}
static void raise_irq(unsigned event, unsigned remaining) {
    uart.event=event;
    NDTR_VALUE=remaining;
    __DSB();
    if (event==HAL_UART_RXEVENT_IDLE) NVIC_SetPendingIRQ(USART1_IRQn);
    else NVIC_SetPendingIRQ(IRQ_DMA);
    __DSB();
    __ISB();
}
static void frame(unsigned offset, unsigned id) {
    uint8_t payload[24]={0};
    VERIFY(udr_frame_encode(app.ring+offset,32,(uint16_t)id,payload,24)==32);
}

static void inject(void *arg) {
    (void)arg;
    VERIFY(udr_cube_service(&app,0)==UDR_RX_WRONG_TASK && releases==1);
    frame(0,10); frame(32,11); frame(64,12); frame(96,13);
    raise_irq(HAL_UART_RXEVENT_IDLE,98);
    VERIFY(services==1 && !nframes);
    raise_irq(HAL_UART_RXEVENT_IDLE,65);
    VERIFY(services==2 && nframes==1);
    raise_irq(HAL_UART_RXEVENT_HT,63);
    VERIFY(services==3 && nframes==2);
    raise_irq(HAL_UART_RXEVENT_IDLE,63);
    VERIFY(services==3);
    raise_irq(HAL_UART_RXEVENT_TC,128);
    VERIFY(services==4 && nframes==4);
    for(unsigned i=0;i<4;++i) VERIFY(ids[i]==10+i);
    uart.error=HAL_UART_ERROR_ORE;
    raise_irq(HAL_UART_RXEVENT_IDLE,128);
    VERIFY(services==5 && lost==1 && releases==2 && starts==2 && aborts==1 && app.port.fault.incidents==1);
    frame(0,20); frame(32,21);
    raise_irq(HAL_UART_RXEVENT_HT,64);
    VERIFY(services==6 && nframes==5 && ids[4]==21 && irq_count==7);
    finish(0);
}

extern unsigned _sbss[], _ebss[];
extern void vPortSVCHandler(void), xPortPendSVHandler(void), xPortSysTickHandler(void);
void boot_entry(void) {
    for(volatile unsigned *p=_sbss;p<_ebss;++p) *p=0;
    model_init();
    const udr_receiver_io io={&app,receive,pause_sender,resume_sender,on_event};
    VERIFY(!udr_receiver_create(&worker,&uart,&io,configMAX_PRIORITIES));
    VERIFY(udr_receiver_create(&worker,&uart,&io,2));
    VERIFY(!udr_receiver_create(&worker,&uart,&io,2));
    VERIFY(xTaskCreateStatic(inject,"test",384,NULL,1,stack,&control));
    vTaskStartScheduler();
    finish(40000);
}

typedef void (*Vector)(void);
__attribute__((section(".vectors"), used)) const Vector vectors[75]={
    [0]=(Vector)0x20010000u, [1]=boot_entry, [2]=trap, [3]=trap, [4]=trap, [5]=trap, [6]=trap,
    [11]=vPortSVCHandler,[14]=xPortPendSVHandler,[15]=xPortSysTickHandler,
    [16+USART1_IRQn]=irq, [16+IRQ_DMA]=irq
};
