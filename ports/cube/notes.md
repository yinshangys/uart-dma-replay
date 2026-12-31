# STM32CubeF4 · NUCLEO-F446RE

上游为 STMicroelectronics 的 [UART_ReceptionToIdle_CircularDMA 示例](https://github.com/STMicroelectronics/STM32CubeF4/blob/fedbbfd96972b1d6d6a59dc96e3c23ebb4ae2c06/Projects/STM32446E-Nucleo/Examples/UART/UART_ReceptionToIdle_CircularDMA/readme.txt#L78-L95)，提交 `fedbbfd96972b1d6d6a59dc96e3c23ebb4ae2c06`。USART2 采用循环 DMA，[接收区固定为 20 字节](https://github.com/STMicroelectronics/STM32CubeF4/blob/fedbbfd96972b1d6d6a59dc96e3c23ebb4ae2c06/Projects/STM32446E-Nucleo/Examples/UART/UART_ReceptionToIdle_CircularDMA/Inc/main.h#L62)。官方举例发送 22 字节时，半满、全满、空闲回调的位置依次为 10、20、2，应用应分别接收 10、10、2 字节。

## 适配范围

- 直接提取 [接收区及双缓冲变量](https://github.com/STMicroelectronics/STM32CubeF4/blob/fedbbfd96972b1d6d6a59dc96e3c23ebb4ae2c06/Projects/STM32446E-Nucleo/Examples/UART/UART_ReceptionToIdle_CircularDMA/Src/main.c#L51-L61) 和 [应用接收回调](https://github.com/STMicroelectronics/STM32CubeF4/blob/fedbbfd96972b1d6d6a59dc96e3c23ebb4ae2c06/Projects/STM32446E-Nucleo/Examples/UART/UART_ReceptionToIdle_CircularDMA/Src/main.c#L345-L398)。为实现每次测试前复位，仅把局部静态变量 `old_pos` 的声明移至相同编译单元的文件作用域，保留原类型、初值、位置判断、搬运循环及双缓冲切换。
- 主机重现 [StartReception 的指针初值](https://github.com/STMicroelectronics/STM32CubeF4/blob/fedbbfd96972b1d6d6a59dc96e3c23ebb4ae2c06/Projects/STM32446E-Nucleo/Examples/UART/UART_ReceptionToIdle_CircularDMA/Src/main.c#L276-L278)。每次回调前将当前 DMA 快照复制进上游接收区，把事件的 `Size` 直接传入。上游回调使用位置判断新增字节，不读剩余计数，也不按事件类别分支。
- 在 [UserDataTreatment 入口](https://github.com/STMicroelectronics/STM32CubeF4/blob/fedbbfd96972b1d6d6a59dc96e3c23ebb4ae2c06/Projects/STM32446E-Nucleo/Examples/UART/UART_ReceptionToIdle_CircularDMA/Src/main.c#L301-L335) 收集应用所获字节。原示例等待 TXE 后逐字节回显；本实验不模拟发送端等待、中断耗时、真实寄存器或回显线路。若使用其他系列 HAL 的回调记录，应注明跨系列回放，相关结果只说明给定事件序列下的应用行为。

## 事件来源

[DMA1 Stream 5](https://github.com/STMicroelectronics/STM32CubeF4/blob/fedbbfd96972b1d6d6a59dc96e3c23ebb4ae2c06/Projects/STM32446E-Nucleo/Examples/UART/UART_ReceptionToIdle_CircularDMA/Src/main.c#L231-L233) 和 [USART2](https://github.com/STMicroelectronics/STM32CubeF4/blob/fedbbfd96972b1d6d6a59dc96e3c23ebb4ae2c06/Projects/STM32446E-Nucleo/Examples/UART/UART_ReceptionToIdle_CircularDMA/Src/stm32f4xx_hal_msp.c#L109-L130) 使用相同的优先级配置。配套 [F4 HAL](https://github.com/STMicroelectronics/stm32f4xx-hal-driver/blob/fc6e7d820491b7bd42758024cdf07902caf4a9f8/Src/stm32f4xx_hal_uart.c#L2484-L2534) 的 DMA 相关回调分支由主机编译执行。半满和全满报告固定界限，空闲事件根据剩余计数得到当前位置。排序实验仅交换写入进度相同时的两次处理次序，保留两次回调各自的位置和缓冲区内容。
