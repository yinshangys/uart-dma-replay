/* The initial MSP is set by the vector table. No runtime stack switching,
 * pin configuration, clock configuration or peripheral access is needed. */
ENTRY(reset)
_start = reset;
MEMORY { RAM (rwx) : ORIGIN = 0x20000000, LENGTH = 8K }
SECTIONS {
  .text : { KEEP(*(.vectors)) *(.text*) *(.rodata*) } > RAM
  .data : { *(.data*) } > RAM
  .bss (NOLOAD) : { . = ALIGN(4); _bss = .; *(.bss*) *(COMMON) . = ALIGN(4); _end = .; } > RAM
  /DISCARD/ : { *(.ARM.exidx*) *(.ARM.extab*) *(.comment*) *(.eh_frame*) }
  ASSERT(_end <= 0x20001c00, "reserve 1 KiB for stack")
}
