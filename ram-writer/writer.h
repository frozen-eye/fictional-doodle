#ifndef RAM_WRITER_H
#define RAM_WRITER_H
#include <stdint.h>
#include <stdbool.h>
#define WR_MAGIC 0x525a4657u
#define WR_SIZE 0x04000000u
#define WR_BUFFER_SIZE 4096u
#define WR_SECTOR 4096u
#define WR_CAP_MAPPED_READ 1u
#define WR_CAP_BUFFERED_PROGRAM 2u
enum { WR_INIT=1, WR_ERASE, WR_PROGRAM, WR_VERIFY, WR_READ, WR_MAP, WR_PROGRAM_BUFFERED };
enum { WR_IDLE=0, WR_BUSY=1, WR_DONE=2,
       WR_ARGUMENT=0x100, WR_NOT_READY, WR_IO, WR_ID, WR_SFDP,
       WR_TIMEOUT, WR_PROTECTED, WR_NEEDS_ERASE, WR_MISMATCH };
typedef struct {
    uint32_t magic, version, command, status, offset, length, jedec, detail;
    uint32_t progress, reserved[7];
} wr_mailbox;
uint32_t writer_execute(volatile wr_mailbox *mailbox, volatile uint8_t *buffer);
#endif
