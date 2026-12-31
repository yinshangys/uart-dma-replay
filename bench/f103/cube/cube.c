/* F103C8 SRAM only. One TX peer drives PA10; the MCU never drives TX.
 * The F1 HAL owns USART1 and DMA1 channel 5 from the point of start.
 * Timings include the same measurement and payload checks on both paths. */
#include "receiver.h"

#define CYCLE DWT->CYCCNT
#define HZ 64000000u
#define CFG ((const volatile uint32_t *)0x20004ee0)
#define FNV 2166136261u
#define PORT worker.link.port
enum { N=128, CORRUPT=2, SIZE_CURSOR=4 };

typedef struct {
    unsigned state,error,cpu,device,kb,hz,cfgr,latency,config[8];
    unsigned pin,level,brr,cr1,cr3,ccr,par,initial;
    unsigned left,ht,tc,idle,dma_irqs,uart_irqs,errors,services;
    udr_input_stats input;
    udr_output_stats output;
    unsigned frame_hash,payload_bad,seq_bad,first,last,free_words;
    unsigned begin,end,irq_total,irq_max,task_total,task_max,ms,raw_hash;
    unsigned incidents,switches,armed,signature;
} Report;
_Static_assert(sizeof(Report)==256, "report ABI");
__attribute__((section(".report"))) static volatile Report q;
static UART_HandleTypeDef uart;
static DMA_HandleTypeDef dma;
static udr_receiver worker;
static unsigned mode, target, delivered, hashed;
static volatile unsigned in_task, started, overhead, t0;
#ifdef UDR_HOLD
/* Separate fault build. Hold interrupts until 160 of 256 bytes have
 * arrived in a 128-byte DMA ring. Keep DMA running throughout. */
static unsigned release_flags, release_left, release_sr, wait_ticks, release_hash;
static unsigned order, loss_calls, events, count, tail;
#endif
extern void vPortSVCHandler(void), xPortPendSVHandler(void), xPortSysTickHandler(void);

static inline unsigned hash(unsigned h, unsigned octet) {
    return (h^(uint8_t)octet)*16777619u;
}

/* The scheduler calls these hooks under BASEPRI. Only the RX task and
 * idle exist. Count intervals *after* data starts, not HAL initialization.
 * Interrupt bodies nested in the task are subtracted once. */
void cube_task_in(const void *task) {
    if (task==(void *)&worker.control && started) {
        ++q.switches;
        in_task=1;
        overhead=0;
        t0=CYCLE;
    }
}
static void task_out(unsigned now) {
    if(in_task) {
        in_task=0;
        unsigned dt=now-t0-overhead;
        q.task_total+=dt;
        if(dt>q.task_max) q.task_max=dt;
    }
}
void cube_task_out(void) { task_out(CYCLE); }

static void stop(unsigned error) __attribute__((noreturn));
static void stop(unsigned error) {
    __disable_irq();
    q.end=CYCLE;
    task_out(q.end);
    SysTick->CTRL=0;
    USART1->CR3=0;
    USART1->CR1=0;
    DMA1_Channel5->CCR=0;
    q.left=DMA1_Channel5->CNDTR;
    q.input=PORT.input;
    q.output=PORT.output;
    q.incidents=PORT.fault.incidents;
#ifdef UDR_HOLD
    if(!error) q.free_words=uxTaskGetStackHighWaterMark(NULL);
    /* Success here means completion of the stimulus. The reader independently
     * checks exact flags, ring snapshot, delivery order and all error counts. */
    q.begin=release_flags;
    q.end=release_left;
    q.irq_total=release_sr;
    q.irq_max=wait_ticks;
    q.task_total=release_hash;
    q.task_max=order;
    q.switches=loss_calls;
    q.ms=events;
    q.armed=tail;
#else
    if(!error) {
        q.free_words=uxTaskGetStackHighWaterMark(NULL);
        unsigned damaged=(mode&CORRUPT)!=0;
        if(q.errors || q.incidents || q.left!=N-target%N ||
           q.input.accepted!=target || q.input.window_gaps || q.input.fifo_refusals ||
           q.output.bytes!=target || q.output.gaps || q.output.frames!=q.config[5] ||
           q.output.crc_errors!=damaged || q.output.format_errors!=damaged ||
           q.output.header_errors || q.output.oversize || q.payload_bad || q.seq_bad ||
           !q.task_total || !q.irq_total || !q.free_words) error=9;
    }
#endif
    q.error=error;
    __DMB();
    q.state=error ? 0xbad00001u : 0x50415353u;
    for(;;) __NOP();
}
void udr_assert(unsigned line) { stop(10000u+line); }
void vApplicationStackOverflowHook(TaskHandle_t task,char *name) {
    (void)task; (void)name; stop(20000);
}
static void trap(void) { stop(30000u+__get_IPSR()); }

/* Clock functions for this fixed register setup only. Neither the HAL
 * core nor RCC driver is linked. FreeRTOS owns the 1 kHz SysTick. */
uint32_t HAL_RCC_GetPCLK1Freq(void) { return HZ/2; }
uint32_t HAL_RCC_GetPCLK2Freq(void) { return HZ; }
uint32_t HAL_GetTick(void) { return q.ms; }
static void tick(void) {
    __disable_irq();
    unsigned a=CYCLE, b=q.irq_total;
    __enable_irq();
    xPortSysTickHandler();
    if(++q.ms>=30000) stop(8);
    __disable_irq();
    if(in_task) overhead+=(CYCLE-a)-(q.irq_total-b);
    __enable_irq();
}

static void irq(unsigned serial) {
    unsigned t=CYCLE;
    if(serial) {
        ++q.uart_irqs;
        HAL_UART_IRQHandler(&uart);
    } else {
        ++q.dma_irqs;
        HAL_DMA_IRQHandler(&dma);
    }
    if(!started && PORT.input.accepted) {
        q.begin=t;
        started=1;
    }
    if(started) {
        unsigned dt=CYCLE-t;
        q.irq_total+=dt;
        if(dt>q.irq_max) q.irq_max=dt;
        if(in_task) overhead+=dt;
    }
}
static void dma_irq(void) { irq(0); }
static void uart_irq(void) { irq(1); }

/* Comparison path. HAL Size is an end position in [1,128]. Normalize
 * Size=128 to zero, use a circular delta with the same queue and parser.
 * This path has no independent boundary/NDTR ambiguity check. */
static void from_size(uint16_t size) {
    udr_admission a=udr_recovery_push(&PORT.queue, worker.link.ring, UDR_END, N-size);
    if(a.event) stop(11);
    PORT.input.accepted+=a.accepted;
    if(a.depth>PORT.input.peak_slots) PORT.input.peak_slots=a.depth;
    if(!a.accepted) { ++PORT.input.idle_noops; return; }
    BaseType_t wake=pdFALSE;
    xTaskNotifyFromISR(worker.link.owner,UDR_RX_DATA,eSetBits,&wake);
    portYIELD_FROM_ISR(wake);
}
void HAL_UARTEx_RxEventCallback(UART_HandleTypeDef *u, uint16_t size) {
    if(u!=&uart || !size || size>N) stop(12);
    switch(HAL_UARTEx_GetRxEventType(u)) {
        case HAL_UART_RXEVENT_HT: ++q.ht; break;
        case HAL_UART_RXEVENT_TC: ++q.tc; break;
        case HAL_UART_RXEVENT_IDLE: ++q.idle; break;
        default: stop(13);
    }
#ifdef UDR_HOLD
    if(count<8) {
        unsigned id=HAL_UARTEx_GetRxEventType(u);
        events|=(id==HAL_UART_RXEVENT_HT?1u:id==HAL_UART_RXEVENT_TC?2u:3u)<<(4*count++);
    }
#endif
    if(mode&SIZE_CURSOR) from_size(size);
    else udr_cube_event_isr(&worker.link,u);
}
void HAL_UART_ErrorCallback(UART_HandleTypeDef *u) {
    q.errors|=u->ErrorCode;
    udr_cube_error_isr(&worker.link,u);
}

static void deliver(void *ctx, const udr_packet *packet) {
    (void)ctx;
    unsigned seq=packet->seq, n=delivered++;
    if(mode&CORRUPT) n+= (n>=2) + (n>=4);
#ifdef UDR_HOLD
    if(n<8) order|=(seq&15u)<<(4*n);
    else if(n<16) tail|=(seq&15u)<<(4*(n-8));
    if(!(mode&SIZE_CURSOR)) n+=6;
#endif
    if(seq!=n) ++q.seq_bad;
#ifdef UDR_HOLD
    if(delivered==1) q.first=seq;
#else
    if(!n) q.first=seq;
#endif
    q.last=seq;
    q.frame_hash=hash(hash(hash(q.frame_hash,seq),seq>>8),packet->length);
    for(unsigned j=0;j<packet->length;++j) {
        if(packet->data[j]!=(seq*19u+j*73u)%11u) { ++q.payload_bad; break; }
    }
}
static int pause_peer(void *ctx) { (void)ctx; return 1; }
static void armed(void *ctx) {
    (void)ctx;
    q.brr=USART1->BRR;
    q.cr1=USART1->CR1;
    q.cr3=USART1->CR3;
    q.ccr=DMA1_Channel5->CCR;
    q.par=DMA1_Channel5->CPAR;
    q.initial=DMA1_Channel5->CNDTR;
    if(q.brr!=q.config[4] || q.initial!=N) stop(6);
    q.armed=CYCLE;
    __DMB();
#ifdef UDR_HOLD
    __disable_irq();
    q.state=2;
    while(!(DMA1->ISR & DMA_ISR_TCIF5) || DMA1_Channel5->CNDTR!=96u) {
        if(CYCLE-q.armed>HZ*20u) stop(70);
    }
    unsigned arrived=CYCLE;
    while(CYCLE-arrived<30u*q.brr) {}
    release_flags=DMA1->ISR & (DMA_ISR_HTIF5|DMA_ISR_TCIF5|DMA_ISR_TEIF5);
    release_left=DMA1_Channel5->CNDTR;
    release_sr=USART1->SR;
    wait_ticks=CYCLE-q.armed;
    release_hash=FNV;
    for(unsigned i=0;i<N;++i) release_hash=hash(release_hash,worker.link.ring[i]);
    if(release_left!=96 || DMA1_Channel5->CNDTR!=96 || release_flags!=0x60000u ||
       !(release_sr&USART_SR_IDLE) || release_sr&15u) stop(71);
    __enable_irq();
#else
    q.state=2;
#endif
}
static void event(void *ctx,unsigned flags) {
    (void)ctx;
#ifdef UDR_HOLD
    if(flags&UDR_RX_LOSS) ++loss_calls;
    if(flags==UDR_RX_LOSS) return;
    flags&=~UDR_RX_LOSS;
#endif
    if(flags!=UDR_RX_DATA || !started) stop(16+flags);
    ++q.services;
    /* The same scratch buffer is reused only on the next drain. */
    unsigned h=q.raw_hash;
    unsigned n=PORT.output.bytes-hashed;
    if(!n || n>64) stop(14);
    for(unsigned i=0;i<n;++i) h=hash(h,worker.link.scratch[i]);
    q.raw_hash=h;
    hashed+=n;
#ifdef UDR_HOLD
    if(q.tc>=2 && hashed==PORT.input.accepted) stop(0);
#else
    if(hashed>=target) stop(0);
#endif
}

#define WAIT(x) do { unsigned c=2000000; while(!(x)) if(!--c) stop(2); } while(0)
static void setup(void) {
    if((RCC->CFGR&0x3fff) || (RCC->CR&3)!=3 || (RCC->CR&(1u<<24))) stop(2);
    FLASH->ACR=(FLASH->ACR&~15u)|2u;
    WAIT((FLASH->ACR&7)==2);
    RCC->CFGR=(14u<<18)|(2u<<14)|(4u<<8);
    RCC->CR|=1u<<24;
    WAIT(RCC->CR&(1u<<25));
    RCC->CFGR|=2;
    WAIT((RCC->CFGR&12u)==8);
    q.hz=HZ;
    q.cfgr=RCC->CFGR;
    q.latency=FLASH->ACR&7;
    CoreDebug->DEMCR|=CoreDebug_DEMCR_TRCENA_Msk;
    CYCLE=0;
    DWT->CTRL|=DWT_CTRL_CYCCNTENA_Msk;
    WAIT(CYCLE!=0);

    RCC->AHBENR|=RCC_AHBENR_DMA1EN;
    RCC->APB2ENR|=RCC_APB2ENR_IOPAEN|RCC_APB2ENR_USART1EN;
    __DSB();
    GPIOA->CRH=(GPIOA->CRH&~0xf00u)|0x400u;
    q.pin=(GPIOA->CRH>>8)&15;
    q.level=(GPIOA->IDR>>10)&1;
    if(q.pin!=4 || !q.level) stop(3);

    uart.Instance=USART1;
    uart.Init.BaudRate=q.config[2];
    uart.Init.Mode=UART_MODE_RX;
    dma.Instance=DMA1_Channel5;
    dma.Init.Mode=DMA_CIRCULAR;
    dma.Init.MemInc=DMA_MINC_ENABLE;
    __HAL_LINKDMA(&uart,hdmarx,dma);
    if(HAL_DMA_Init(&dma)!=HAL_OK || HAL_UART_Init(&uart)!=HAL_OK) stop(4);
    NVIC_SetPriorityGrouping(3);
    NVIC_SetPriority(USART1_IRQn,6);
    NVIC_SetPriority(DMA1_Channel5_IRQn,6);
}
extern volatile unsigned _sbss[], _ebss[];
void reset(void) {
    __disable_irq();
    SCB->VTOR=0x20000000;
    __DSB(); __ISB();
    for(volatile unsigned *p=_sbss; p<_ebss; ++p) *p=0;
    for(unsigned i=0;i<64;i++) ((volatile unsigned *)&q)[i]=0;
    q.state=1;
#ifdef UDR_HOLD
    q.signature=0x48414c33u;
#else
    q.signature=0x48414c32u;
#endif
    q.cpu=SCB->CPUID;
    q.device=DBGMCU->IDCODE;
    q.kb=*(const volatile uint16_t *)0x1ffff7e0u;
    unsigned sum=0;
    for(unsigned i=0;i<8;++i) {q.config[i]=CFG[i]; sum^=q.config[i];}
    mode=q.config[1];
    target=q.config[3];
    unsigned baud=q.config[2];
    if(sum || q.cpu!=0x411fc231 || q.device!=0x20036410 || q.kb!=64 ||
       q.config[0]!=0x2331f103 || (mode&~7u) || !(mode&1) ||
       (baud!=115200 && baud!=1000000) || !target || target>32768 ||
       q.config[4]!=(HZ+baud/2)/baud || !q.config[5] || q.config[5]>target/8 ||
       !q.config[6] || q.config[6]>9) stop(1);
#ifdef UDR_HOLD
    if(target!=256 || (mode!=1 && mode!=5) || q.config[5]!=8) stop(72);
#endif
    q.frame_hash=FNV;
    q.raw_hash=FNV;
    setup();
    const udr_receiver_io io={NULL,deliver,pause_peer,armed,event};
    if(!udr_receiver_create(&worker,&uart,&io,2)) stop(5);
    vTaskStartScheduler();
    stop(7);
}
typedef void (*Vector)(void);
__attribute__((section(".vectors"), used)) static const Vector vectors[54]={
    [0]=(Vector)0x20004ee0u,[1]=reset,[2 ... 10]=trap,[11]=vPortSVCHandler,
    [12 ... 13]=trap,[14]=xPortPendSVHandler,[15]=tick,[16 ... 30]=trap,[31]=dma_irq,
    [32 ... 52]=trap,[53]=uart_irq
};
