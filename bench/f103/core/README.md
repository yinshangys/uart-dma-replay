# Cortex-M3 组件自测

从项目根目录运行，需要 Python 3.10+ 和 Zig 0.13.0。第二条命令还需要带有 STM32VLDISCOVERY 机型的 QEMU，已在 9.2.4 上验证。两条命令均可离线执行，不访问开发板。

~~~sh
python bench/f103/core/build.py --zig zig
python bench/f103/core/build.py --zig zig --qemu qemu-system-arm
~~~

可用带引号的可执行文件路径替换命令名。默认输出到 build/f103-core，可用 --out 指定其他目录。比较重建结果时，以 8 KiB 的 emulated_sram.bin 为准。m3.elf 含调试路径，文件摘要可能因工作目录不同而改变。

脚本复用 [test_port.c](../../../firmware/examples/test_port.c) 的六组测试，只把主机的标准库和打印、报错逻辑替换为 SRAM 结果记录。测试覆盖参数检查、环形缓冲边界、协议错误、故障恢复、自定义解析和混合 IDLE 流。输入由软件生成，不测量真实串口、DMA 或中断时序。

| 位置 | 含义 |
| --- | --- |
| 0x20000000 | SRAM 镜像起点，前 64 字节为向量表 |
| 0x20002000 | 初始 MSP，向下增长 |
| 0x200010C1 | 当前构建的 Thumb 复位入口 |
| 0x200018C0 | 5 个小端 32 位结果字，按顺序为状态、失败行号、字节数、帧数、缺口数 |

成功时结果为 0x50415353、0、130782、4096、0。状态为 0xBAD00001 时，第二个字给出生成文件 test_m3.c 的失败行号，0xFFFFFFFF 表示异常处理程序进入。构建工具验证 ELF 的实际结果地址，发现变化时拒绝生成镜像。

QEMU 将 vectors.bin 映射到地址零以模拟启动，程序在 SRAM 执行。结束后工具检查 qemu_after.bin 的结果字、代码完整性及栈下的 0xA5 连续填充区。填充检查仅反映本次运行的写入范围。

当前 8 KiB 镜像的 SHA-256 为 c9c59c146560a4e5e2a6b36b48756f5986989666455e37b992e5b4ba4e6ebe51。
