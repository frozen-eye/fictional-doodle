ENTRY(_entry)
MEMORY { BTCM (rwx) : ORIGIN = 0x00102000, LENGTH = 0xb000 }
SECTIONS {
    .vectors : { KEEP(*(.vectors)) } > BTCM
    .text : { *(.text.start) *(.text*) *(.rodata*) } > BTCM
    .data : { *(.data*) } > BTCM
    .bss (NOLOAD) : ALIGN(4) {
        __bss_start = .; *(.bss*) *(COMMON) . = ALIGN(4); __bss_end = .;
    } > BTCM
    ASSERT(__bss_end <= 0x0010c000, "writer overlaps stack")
    __stack_top = 0x0010d000;
    .mailbox 0x0010d000 (NOLOAD) : { KEEP(*(.mailbox)) }
    .buffer 0x0010e000 (NOLOAD) : { KEEP(*(.buffer)) }
    ASSERT(SIZEOF(.mailbox) == 64, "mailbox ABI mismatch")
    ASSERT(SIZEOF(.buffer) == 4096, "staging ABI mismatch")
    /DISCARD/ : { *(.comment*) *(.ARM.exidx*) *(.ARM.extab*) *(.note*) }
}
