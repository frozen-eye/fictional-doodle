#include "writer.h"
#include "board.h"

static bool ready;
static uint8_t read_opcode, program_opcode, erase_opcode;

static bool transfer(uint8_t command, uint32_t address, uint8_t address_length,
                     uint8_t dummy, uint8_t length, uint64_t *data, bool write)
{
    return board_transfer(command, address, address_length, dummy, length, data, write);
}
static bool status(uint8_t *value)
{
    uint64_t data=0;
    if (!transfer(0x05,0,0,0,1,&data,false)) return false;
    *value=(uint8_t)data;
    return true;
}
static uint32_t wait_ready(uint32_t polls)
{
    uint8_t value;
    while (polls--) {
        if (!status(&value)) return WR_IO;
        if (!(value & 1u)) return WR_DONE;
        board_delay_us(100);
    }
    return WR_TIMEOUT;
}
static uint32_t enable_write(void)
{
    uint8_t value;
    uint32_t result=wait_ready(1000);
    if (result != WR_DONE) return result;
    if (!transfer(0x06,0,0,0,0,0,true) || !status(&value)) return WR_IO;
    return (value & 2u) ? WR_DONE : WR_PROTECTED;
}
static bool sfdp(uint32_t address, uint8_t *out, uint32_t length)
{
    while (length) {
        uint8_t count=length>8 ? 8 : (uint8_t)length;
        uint64_t data=0;
        if (!transfer(0x5a,address,3,8,count,&data,false)) return false;
        for (uint8_t i=0;i<count;i++) out[i]=(uint8_t)(data>>(i*8));
        out+=count; address+=count; length-=count;
    }
    return true;
}
static uint32_t little32(const uint8_t *p)
{
    return (uint32_t)p[0] | (uint32_t)p[1]<<8 | (uint32_t)p[2]<<16 | (uint32_t)p[3]<<24;
}
/* Parse only the uniform 64 MiB/256-byte-page profile that this writer supports.
 * Never infer an erase opcode from density or JEDEC identity alone. */
static bool discover(void)
{
    uint8_t header[8], parameter[8], bfpt[44], bait[8];
    uint32_t bfpt_address=0, bait_address=0;
    uint8_t bfpt_length=0, bait_length=0;
    if (!sfdp(0,header,8) || little32(header)!=0x50444653u || header[5]!=1 || header[6]>15)
        return false;
    for (uint32_t i=0;i<=(uint32_t)header[6];i++) {
        if (!sfdp(8+i*8,parameter,8)) return false;
        uint32_t address=(uint32_t)parameter[4] | (uint32_t)parameter[5]<<8 | (uint32_t)parameter[6]<<16;
        if (parameter[2]!=1) continue;
        if (parameter[0]==0 && parameter[7]==0xff) {
            bfpt_address=address; bfpt_length=parameter[3];
        }
        if (parameter[0]==0x84 && parameter[7]==0xff) {
            bait_address=address; bait_length=parameter[3];
        }
        /* Nonuniform sector maps need a richer parser. */
        if (parameter[0]==0x81 && parameter[7]==0xff) return false;
    }
    if (bfpt_length<11 || !sfdp(bfpt_address,bfpt,sizeof bfpt)) return false;
    if (little32(bfpt+4)!=0x1fffffffu || ((little32(bfpt+40)>>4)&15u)!=8u) return false;
    uint32_t address_mode=(little32(bfpt)>>17)&3u;
    if (address_mode==2) {
        /* Permanent four-byte-address devices use the ordinary SPI opcodes. */
        read_opcode=0x03; program_opcode=0x02;
        for (uint32_t i=0;i<4;i++)
            if (bfpt[28+i*2]==12 && bfpt[29+i*2]==0x20) { erase_opcode=0x20; return true; }
    } else if (address_mode==1 && bait_length>=2 && sfdp(bait_address,bait,8)) {
        uint32_t caps=little32(bait);
        if ((caps & 0x41u)!=0x41u) return false; /* 13h read and 12h program */
        for (uint32_t i=0;i<4;i++) {
            if (bfpt[28+i*2]==12 && (caps & (1u<<(9+i))) && bait[4+i]==0x21) {
                read_opcode=0x13; program_opcode=0x12; erase_opcode=0x21; return true;
            }
        }
    }
    return false;
}
static uint32_t initialize(volatile wr_mailbox *m)
{
    uint64_t id=0;
    ready=false;
    if (!board_init()) return WR_IO;
    /* Do not reset a flash that may still be completing an earlier operation. */
    uint32_t result=wait_ready(100000);
    if (result!=WR_DONE) return result;
    if (!transfer(0x9f,0,0,0,3,&id,false)) return WR_IO;
    m->jedec=((uint32_t)id & 0xffu)<<16 | ((uint32_t)id & 0xff00u) | (((uint32_t)id>>16)&0xffu);
    if (m->jedec!=0xc2351au) return WR_ID;
    if (!discover()) return WR_SFDP;
    ready=true;
    return WR_DONE;
}
static uint32_t read_compare(uint32_t offset, uint32_t length,
                             volatile uint8_t *buffer, bool copy, bool erased,
                             volatile wr_mailbox *m)
{
    for (uint32_t done=0;done<length;) {
        uint8_t count=(length-done)>8 ? 8 : (uint8_t)(length-done);
        uint64_t data=0;
        if (!transfer(read_opcode,offset+done,4,0,count,&data,false)) return WR_IO;
        for (uint8_t i=0;i<count;i++) {
            uint8_t value=(uint8_t)(data>>(i*8));
            if (copy) buffer[done+i]=value;
            else if (value != (erased ? 0xff : buffer[done+i])) {
                m->detail=offset+done+i;
                return WR_MISMATCH;
            }
        }
        done+=count;
    }
    return WR_DONE;
}
/* Compare the exact requested edges and address-boundary samples with the
 * independent direct-command path before exposing the map to the host. */
static uint32_t validate_map(uint32_t offset, uint32_t length, volatile wr_mailbox *m)
{
    if (!board_map_read(read_opcode)) return WR_IO;
    const uint32_t samples[] = {0, 0x00fffff0u, 0x01000000u, WR_SIZE-32u, offset,
                               offset + length - (length > 32 ? 32 : length)};
    for (uint32_t n=0; n<sizeof(samples)/sizeof(samples[0]); n++) {
        uint32_t count=WR_SIZE-samples[n];
        if (count>32) count=32;
        uint8_t mapped[32];
        if (!board_read_mapped(samples[n],mapped,count)) return WR_IO;
        for (uint32_t done=0; done<count;) {
            uint8_t size=count-done>8 ? 8 : (uint8_t)(count-done);
            uint64_t data=0;
            if (!transfer(read_opcode,samples[n]+done,4,0,size,&data,false)) return WR_IO;
            for (uint8_t i=0; i<size; i++) {
                if (mapped[done+i]!=(uint8_t)(data>>(i*8))) {
                    m->detail=samples[n]+done+i;
                    return WR_MISMATCH;
                }
            }
            done+=size;
        }
    }
    m->reserved[1]=0x60000000u;
    return WR_DONE;
}
uint32_t writer_execute(volatile wr_mailbox *m, volatile uint8_t *buffer)
{
    uint32_t command=m->command, offset=m->offset, length=m->length, result;
    m->detail=0; m->progress=0;
    if (command==WR_INIT) return initialize(m);
    if (command<WR_ERASE || command>WR_PROGRAM_BUFFERED) return WR_ARGUMENT;
    if (!ready) return WR_NOT_READY;
    if (!length || offset>=WR_SIZE || length>WR_SIZE-offset) return WR_ARGUMENT;
    if (command!=WR_ERASE && command!=WR_MAP && length>WR_BUFFER_SIZE) return WR_ARGUMENT;
    if (command==WR_ERASE && ((offset | length) & (WR_SECTOR-1))) return WR_ARGUMENT;
    result=wait_ready(100000);
    if (result!=WR_DONE) { ready=false; return result; }
    if (command==WR_MAP) {
        m->reserved[1]=0;
        return validate_map(offset,length,m);
    }
    if (command==WR_READ || command==WR_VERIFY)
        return read_compare(offset,length,buffer,command==WR_READ,false,m);
    if (command==WR_ERASE) {
        for (uint32_t done=0;done<length;done+=WR_SECTOR) {
            result=enable_write();
            if (result!=WR_DONE) goto failure;
            if (!transfer(erase_opcode,offset+done,4,0,0,0,true)) { result=WR_IO; goto failure; }
            result=wait_ready(100000); /* conservative software budget, nominal >=10 s */
            if (result!=WR_DONE) goto failure;
            result=read_compare(offset+done,WR_SECTOR,buffer,false,true,m);
            if (result!=WR_DONE) goto failure;
            m->progress=done+WR_SECTOR;
        }
        return WR_DONE;
    }
    /* Preflight the entire request before any write: reject forbidden 0 -> 1. */
    for (uint32_t done=0;done<length;) {
        uint8_t count=(length-done)>8 ? 8 : (uint8_t)(length-done);
        uint64_t old=0;
        if (!transfer(read_opcode,offset+done,4,0,count,&old,false)) return WR_IO;
        for (uint8_t i=0;i<count;i++) {
            if (((uint8_t)(old>>(i*8)) & buffer[done+i]) != buffer[done+i]) {
                m->detail=offset+done+i; return WR_NEEDS_ERASE;
            }
        }
        done+=count;
    }
    for (uint32_t done=0;done<length;) {
        uint32_t count=length-done, page_left=256-((offset+done)&255u);
        bool buffered=command==WR_PROGRAM_BUFFERED;
        uint32_t limit=buffered ? 64U-((offset+done)&63U) : 8U;
        if (count>limit) count=limit;
        if (count>page_left) count=page_left;
        result=enable_write();
        if (result!=WR_DONE) goto failure;
        if (buffered) {
            if (!board_program_buffer(program_opcode,offset+done,buffer+done,count)) {
                result=WR_IO; goto failure;
            }
        } else {
            uint64_t data=0;
            for (uint32_t i=0;i<count;i++) data |= (uint64_t)buffer[done+i]<<(i*8);
            if (!transfer(program_opcode,offset+done,4,0,(uint8_t)count,&data,true)) {
                result=WR_IO; goto failure;
            }
        }
        result=wait_ready(1000);
        if (result!=WR_DONE) goto failure;
        uint8_t after;
        if (!status(&after)) { result=WR_IO; goto failure; }
        if (after & 2U) { result=WR_PROTECTED; goto failure; }
        done+=count; m->progress=done;
    }
    result=read_compare(offset,length,buffer,false,false,m);
    if (result==WR_DONE) return result;
failure:
    /* Require reinitialization after an uncertain destructive operation. */
    ready=false;
    return result;
}
#ifndef WRITER_TEST
__attribute__((section(".mailbox"))) volatile wr_mailbox mailbox;
__attribute__((section(".buffer"))) volatile uint8_t staging[WR_BUFFER_SIZE];
void writer_main(void)
{
    mailbox.magic=WR_MAGIC; mailbox.version=1;
    mailbox.command=0; mailbox.jedec=0; mailbox.detail=0; mailbox.progress=0;
    mailbox.reserved[0]=WR_CAP_MAPPED_READ | WR_CAP_BUFFERED_PROGRAM; mailbox.reserved[1]=0;
    __asm__ volatile("dsb sy" ::: "memory");
    mailbox.status=WR_IDLE;
    for (;;) {
        if (mailbox.status==WR_BUSY) {
            __asm__ volatile("dsb sy" ::: "memory");
            uint32_t result=writer_execute(&mailbox,staging);
            __asm__ volatile("dsb sy" ::: "memory");
            mailbox.status=result;
            __asm__ volatile("dsb sy" ::: "memory");
        }
    }
}
#endif
