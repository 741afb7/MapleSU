.global _start
.text
_start:
    mov x0, #1
    adr x1, message
    mov x2, #message_end-message
    mov x8, #64
    svc #0
1:  wfe
    b 1b
message:
    .ascii "MAPLESU_RAW_POST_INIT_EXEC_REACHED\n"
message_end:
