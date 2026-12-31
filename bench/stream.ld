ENTRY(Reset_Handler)
_start = Reset_Handler;
MEMORY {
  CODE (rwx) : ORIGIN = 0x20000000, LENGTH = 24K
  STACK (rw) : ORIGIN = 0x20006000, LENGTH = 8K
  RESULTS (rw) : ORIGIN = 0x20008000, LENGTH = 96K
}
SECTIONS {
  .vectors : { KEEP(*(.vectors)) } > CODE
  .text : { *(.text*) *(.rodata*) } > CODE
  .data : { *(.data*) } > CODE
  .bss (NOLOAD) : { *(.bss*) *(COMMON) } > CODE
  .capture (NOLOAD) : { KEEP(*(.capture)) } > RESULTS
  /DISCARD/ : { *(.ARM.exidx*) *(.ARM.extab*) *(.comment*) *(.eh_frame*) }
}
ASSERT(SIZEOF(.capture) == 83840, "unexpected capture format")
ASSERT(SIZEOF(.vectors) == 300, "incorrect vector extent")
