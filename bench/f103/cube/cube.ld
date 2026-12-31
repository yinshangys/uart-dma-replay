ENTRY(reset)
_start = reset;
MEMORY {
    SRAM (rwx) : ORIGIN = 0x20000000, LENGTH = 0x4ee0
    CONFIG (r) : ORIGIN = 0x20004ee0, LENGTH = 32
    RESULT (rw) : ORIGIN = 0x20004f00, LENGTH = 256
}
SECTIONS {
    .vectors : { KEEP(*(.vectors)) } > SRAM
    .text : { *(.text*) *(.rodata*) . = ALIGN(8); } > SRAM
    .data : { *(.data*) . = ALIGN(8); } > SRAM
    .bss (NOLOAD) : {
        . = ALIGN(8); _sbss = .; *(.bss*) *(COMMON) . = ALIGN(8); _ebss = .;
    } > SRAM
    .capture (NOLOAD) : { KEEP(*(.report)) } > RESULT
    /DISCARD/ : { *(.ARM.exidx*) *(.ARM.extab*) *(.comment*) *(.eh_frame*) }
}
ASSERT(SIZEOF(.vectors) == 216, "F103 USART1 vector table")
ASSERT(SIZEOF(.capture) == 256, "capture layout changed")
ASSERT(_ebss <= ORIGIN(CONFIG)-1024, "less than 1 KiB for MSP")
