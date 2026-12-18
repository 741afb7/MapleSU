// Minimal PID 1 for stock/patched kernel boot regression; no Android services.
.global _start
.text
_start:
    mov x0, #1
    adr x1, message
    mov x2, #message_end-message
    mov x8, #64
    svc #0
    mov x0, #-100
    adr x1, bridge_path
    mov x2, #0
    mov x3, #0
    mov x8, #56
    svc #0
    tbnz x0, #63, poweroff
    mov x19, x0
    mov x0, #-100
    adr x1, parameter_path
    mov x2, #0
    mov x3, #0
    mov x8, #56
    svc #0
    tbnz x0, #63, module_failed
    adr x1, parameters
    mov x2, #63
    mov x8, #63
    svc #0
    tbnz x0, #63, module_failed
    mov x0, x19
    adr x1, parameters
    mov x2, #0
    mov x8, #273
    svc #0
    cbnz x0, module_failed
    mov x0, #1
    adr x1, module_ok
    mov x2, #module_ok_end-module_ok
    mov x8, #64
    svc #0
    b poweroff
module_failed:
    mov x0, #1
    adr x1, module_error
    mov x2, #module_error_end-module_error
    mov x8, #64
    svc #0
poweroff:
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
bridge_path:
    .asciz "/bridge.ko"
parameter_path:
    .asciz "/parameters"
module_ok:
    .ascii "MAPLESU_QEMU_MODULE_LOADED\n"
module_ok_end:
module_error:
    .ascii "MAPLESU_QEMU_MODULE_FAILED\n"
module_error_end:

.bss
.balign 16
parameters:
    .skip 64
