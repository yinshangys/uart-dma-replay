ENTRY(reset)
_start = reset;
MEMORY {
    CODE (rwx) : ORIGIN = 0x20000000, LENGTH = 8K
    STACK (rw) : ORIGIN = 0x20002000, LENGTH = 4K
    RESULT (rw) : ORIGIN = 0x20003000, LENGTH = 384
}
SECTIONS {
    .text : { KEEP(*(.vectors)) *(.text*) *(.rodata*) } > CODE
    .data : { *(.data*) } > CODE
    .bss (NOLOAD) : {
        . = ALIGN(4); _sbss = .; *(.bss*) *(COMMON) . = ALIGN(4); _ebss = .;
    } > CODE
    .capture (NOLOAD) : { KEEP(*(.report)) } > RESULT
    /DISCARD/ : { *(.ARM.exidx*) *(.ARM.extab*) *(.comment*) *(.eh_frame*) }
}
ASSERT(SIZEOF(.capture) == 384, "wrong F103 report ABI")
ASSERT(_ebss <= ORIGIN(STACK), "program does not fit")
