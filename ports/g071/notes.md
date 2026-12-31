# Karl Yamashita 的 Nucleo-G071RB 串口接收示例

上游为 [Nucleo-G071RB_UART_DMA_Idle_Circular](https://github.com/karlyamashita/Nucleo-G071RB_UART_DMA_Idle_Circular/tree/2f8911bb90cf7a3647a579f52e17b5c887ce43b9)，固定提交 `2f8911bb90cf7a3647a579f52e17b5c887ce43b9`。测试从 USART2 的接收回调进入，观察字节从 DMA 内存转入软件环形缓冲区的过程。

## 原始配置

- [串口初始化](https://github.com/karlyamashita/Nucleo-G071RB_UART_DMA_Idle_Circular/blob/2f8911bb90cf7a3647a579f52e17b5c887ce43b9/Core/Src/main.c#L168-L178) 使用 USART2、115200、8N1。[DMA 及串口中断配置](https://github.com/karlyamashita/Nucleo-G071RB_UART_DMA_Idle_Circular/blob/2f8911bb90cf7a3647a579f52e17b5c887ce43b9/Core/Src/stm32g0xx_hal_msp.c#L125-L161) 使用按字节递增的循环接收。DMA1 通道 1 和 USART2 的中断优先级均为 0，见 [DMA 中断初始化](https://github.com/karlyamashita/Nucleo-G071RB_UART_DMA_Idle_Circular/blob/2f8911bb90cf7a3647a579f52e17b5c887ce43b9/Core/Src/main.c#L211-L216)。
- [接收器头文件](https://github.com/karlyamashita/Nucleo-G071RB_UART_DMA_Idle_Circular/blob/2f8911bb90cf7a3647a579f52e17b5c887ce43b9/Core/Inc/UART_DMA_Idle_Circular_Drv_STM32.h#L11-L15) 指定 DMA 环长 16 字节，软件环长 256 字节。[实例初始化](https://github.com/karlyamashita/Nucleo-G071RB_UART_DMA_Idle_Circular/blob/2f8911bb90cf7a3647a579f52e17b5c887ce43b9/Core/Src/PollingRoutine.c#L41-L60) 对 DMA 写入指针开启 SkipOverFlow，软件环启用待处理计数。
- 工程自带 G0 HAL 在 [HT](https://github.com/karlyamashita/Nucleo-G071RB_UART_DMA_Idle_Circular/blob/2f8911bb90cf7a3647a579f52e17b5c887ce43b9/Drivers/STM32G0xx_HAL_Driver/Src/stm32g0xx_hal_uart.c#L3806-L3826) 上报 8，在 [TC](https://github.com/karlyamashita/Nucleo-G071RB_UART_DMA_Idle_Circular/blob/2f8911bb90cf7a3647a579f52e17b5c887ce43b9/Drivers/STM32G0xx_HAL_Driver/Src/stm32g0xx_hal_uart.c#L3776-L3787) 上报 16。在 [空闲中断](https://github.com/karlyamashita/Nucleo-G071RB_UART_DMA_Idle_Circular/blob/2f8911bb90cf7a3647a579f52e17b5c887ce43b9/Drivers/STM32G0xx_HAL_Driver/Src/stm32g0xx_hal_uart.c#L2483-L2525) 中仅当剩余计数大于 0 且小于 16 时上报位置，恰好整圈结束后不另发 IDLE。若使用按回调服务时刻的写指针上报 HT 和 TC 的时序模型，结果只用于跨模型对比。

## 适配与判读

`prepare.py` 依次登记三个原始文件和 SHA-256。加载器核对原始字节后，以 LF 连接规范化的源码。提取器原样保留下列四个函数体。

1. [UART_DMA_GetSize](https://github.com/karlyamashita/Nucleo-G071RB_UART_DMA_Idle_Circular/blob/2f8911bb90cf7a3647a579f52e17b5c887ce43b9/Core/Src/UART_DMA_Idle_Circular_Drv_STM32.c#L65-L81) 按当前和上次 Size 求增量。两个位置相同时，增量为零。只有位置无法分辨期间是否又写了整圈。
2. [HAL_UARTEx_RxEventCallback](https://github.com/karlyamashita/Nucleo-G071RB_UART_DMA_Idle_Circular/blob/2f8911bb90cf7a3647a579f52e17b5c887ce43b9/Core/Src/HAL_Callbacks.c#L14-L30) 将增量字节复制到软件环。提取器定位实际回调文件，跳过驱动文件注释内的同名教程片段。
3. [RingBuff_Ptr_Input 与 RingBuff_Ptr_Output](https://github.com/karlyamashita/Nucleo-G071RB_UART_DMA_Idle_Circular/blob/2f8911bb90cf7a3647a579f52e17b5c887ce43b9/Core/Src/RingBuffer.c#L22-L50) 推进两个环的指针。原回调比较有符号循环变量与无符号计数，适配层仅在包含上游片段时局部关闭相应编译警告。

适配层提供接收路径使用的最小结构、一个串口对象和两个固定长度的数组。每条测试流开始前清空状态。每次回调前复制该时刻的 DMA 快照，回调返回后立即排空软件环，逐字节核对。模拟假定回调执行时 DMA 快照稳定，后续消费者来得及处理。应用层的换行分包、指令队列、串口发送及消费者积压不在验证范围内。该实现直接使用 HAL 提供的 Size，未从硬件再次读取 NDTR。

上游原文件与提取片段留在本机构建缓存，发行包仅含适配代码及来源索引。
