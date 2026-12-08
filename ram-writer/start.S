.syntax unified
.cpu cortex-r52
.arm
.section .vectors,"ax"
.global _entry
_entry:
    b _start
    b fault
    b fault
    b fault
    b fault
    b fault
    b fault
    b fault
.section .text.start,"ax"
.global _start
_start:
    cpsid aif
    ldr sp, =__stack_top
    mrc p15, 0, r0, c1, c0, 0
    bic r0, r0, #0x2000
    mcr p15, 0, r0, c1, c0, 0
    isb sy
    ldr r0, =_entry
    mcr p15, 0, r0, c12, c0, 0
    dsb sy
    isb sy
    ldr r0, =__bss_start
    ldr r1, =__bss_end
    mov r2, #0
1:  cmp r0, r1
    strlo r2, [r0], #4
    blo 1b
    bl writer_main
fault:
    b fault
