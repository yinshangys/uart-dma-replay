/* Host-test double only. No STM32 registers or HAL sources. */
#ifndef UDR_TEST_DMA_H
#define UDR_TEST_DMA_H
#include <stdint.h>
enum { DMA_PERIPH_TO_MEMORY = 1, DMA_CIRCULAR, DMA_PINC_DISABLE,
       DMA_MINC_ENABLE, DMA_PDATAALIGN_BYTE, DMA_MDATAALIGN_BYTE, DMA_FIFOMODE_DISABLE };
typedef struct {
    unsigned Direction, Mode, PeriphInc, MemInc, PeriphDataAlignment, MemDataAlignment, FIFOMode;
} DMA_InitTypeDef;
typedef struct {
    volatile unsigned CR;
    volatile uintptr_t PAR, M0AR;
} DMA_Stream_TypeDef;
enum { HAL_DMA_STATE_READY = 1, HAL_DMA_STATE_BUSY };
enum { HAL_DMA_ERROR_NONE = 0, HAL_DMA_ERROR_TE = 1 };
enum { HAL_UNLOCKED = 0, HAL_LOCKED = 1 };
enum { DMA_SxCR_EN = 1, DMA_IT_HT = 2, DMA_IT_TC = 4,
       DMA_IT_TE = 8, DMA_IT_DME = 16, DMA_SxCR_CIRC = 32 };
typedef struct {
    DMA_Stream_TypeDef *Instance;
    void *Parent;
    unsigned State, Lock, ErrorCode;
    DMA_InitTypeDef Init;
    unsigned ndtr, pending;
} DMA_HandleTypeDef;
#define __HAL_DMA_GET_COUNTER(d) ((d)->ndtr)
#define __HAL_DMA_GET_TE_FLAG_INDEX(d) 0x04u
#define __HAL_DMA_GET_DME_FLAG_INDEX(d) 0x08u
#define __HAL_DMA_GET_HT_FLAG_INDEX(d) 0x10u
#define __HAL_DMA_GET_TC_FLAG_INDEX(d) 0x20u
#define __HAL_DMA_GET_FLAG(d, mask) ((d)->pending & (mask))
#endif
