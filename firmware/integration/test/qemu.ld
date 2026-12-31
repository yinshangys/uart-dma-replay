/* QEMU MPS2 AN386. Keep the first SRAM words for the QMP result. */
ENTRY(boot_entry)
_start = boot_entry;
MEMORY {
    CODE (rx) : ORIGIN = 0, LENGTH = 64K
    DATA (rw) : ORIGIN = 0x20000100, LENGTH = 48K
}
SECTIONS {
    .vectors : { KEEP(*(.vectors)) } > CODE
    .text : { *(.text*) *(.rodata*) } > CODE
    .data : { *(.data*) } > DATA
    .bss (NOLOAD) : {
        . = ALIGN(8); _sbss = .; *(.bss*) *(COMMON) . = ALIGN(8); _ebss = .;
    } > DATA
    /DISCARD/ : { *(.ARM.exidx*) *(.ARM.extab*) *(.comment*) *(.eh_frame*) }
}
ASSERT(SIZEOF(.vectors) == 300, "QEMU vector table")
