// Minimal PID 1 for stock/patched kernel boot regression; no Android services.
.global _start
.text
_start:
    mov x0, #1
    adr x1, message
    mov x2, #message_end-message
    mov x8, #64
    svc #0
    movz x0, #0xdead
    movk x0, #0xfee1, lsl #16
    movz x1, #0x1969
    movk x1, #0x2812, lsl #16
    movz x2, #0xfedc
    movk x2, #0x4321, lsl #16
    mov x3, #0
    mov x8, #142
    svc #0
1:  b 1b
message:
    .ascii "MAPLESU_QEMU_INIT_REACHED\n"
message_end:
