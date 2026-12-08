#include "writer.h"
#include "board.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static uint8_t flash[WR_SIZE], sf[256], buffer[WR_BUFFER_SIZE];
static wr_mailbox m;
static bool init_ok, wel_fail, ignore_program, ignore_erase, io_fail, busy;
static bool latch, permanent, busy_after_program, map_ok, map_corrupt;
static bool buffer_fail, keep_wel;
static uint32_t buffered_programs;
static uint32_t map_calls, mapped_reads;
static uint32_t identity, programs, erases, enables, last_address, max_count;

static void put32(uint8_t *p, uint32_t v)
{
    for (unsigned i=0;i<4;i++) p[i]=(uint8_t)(v>>(i*8));
}
static void profile(bool fixed4)
{
    memset(sf,0,sizeof sf);
    memcpy(sf,"SFDP",4); sf[4]=6; sf[5]=1; sf[6]=1;
    sf[8]=0; sf[9]=6; sf[10]=1; sf[11]=11; sf[12]=64; sf[15]=0xff;
    sf[16]=0x84; sf[17]=1; sf[18]=1; sf[19]=2; sf[20]=128; sf[23]=0xff;
    put32(sf+64,(fixed4?2u:1u)<<17);
    put32(sf+68,0x1fffffffu);
    sf[64+28]=12; sf[64+29]=0x20;
    put32(sf+64+40,8u<<4);
    put32(sf+128,0x41u|(1u<<9)); sf[132]=0x21;
    permanent=fixed4;
}
static void reset(bool fixed4)
{
    memset(&m,0,sizeof m); memset(buffer,0xff,sizeof buffer);
    memset(flash,0xff,sizeof flash);
    init_ok=true; wel_fail=ignore_program=ignore_erase=io_fail=busy=latch=false;
    busy_after_program=false; buffer_fail=keep_wel=false; buffered_programs=0;
    map_ok=true; map_corrupt=false; map_calls=mapped_reads=0;
    identity=0x1a35c2; programs=erases=enables=last_address=max_count=0;
    profile(fixed4);
}
bool board_init(void) { return init_ok; }
void board_delay_us(uint32_t us) { assert(us==100); }
bool board_transfer(uint8_t cmd,uint32_t addr,uint8_t addrlen,uint8_t dummy,
                    uint8_t len,uint64_t *data,bool write)
{
    if (io_fail) return false;
    assert(len<=8);
    if (cmd==0x05) { assert(!write && len==1); *data=(busy?1u:0u)|(latch?2u:0u); return true; }
    if (cmd==0x9f) { assert(!write && len==3); *data=identity; return true; }
    if (cmd==0x5a) {
        assert(!write && addrlen==3 && dummy==8 && addr+len<=sizeof sf);
        *data=0; for (unsigned i=0;i<len;i++) *data|=(uint64_t)sf[addr+i]<<(i*8);
        return true;
    }
    if (cmd==0x06) { assert(write && !len); ++enables; latch=!wel_fail; return true; }
    assert(addrlen==4 && dummy==0 && addr<WR_SIZE && len<=WR_SIZE-addr);
    last_address=addr;
    if (cmd==(permanent?0x03:0x13)) {
        assert(!write); *data=0;
        for (unsigned i=0;i<len;i++) *data|=(uint64_t)flash[addr+i]<<(i*8);
        return true;
    }
    if (cmd==(permanent?0x02:0x12)) {
        assert(write && latch && len && ((addr&255u)+len)<=256);
        ++programs; if (len>max_count) max_count=len;
        if (!ignore_program) for (unsigned i=0;i<len;i++) flash[addr+i]&=(uint8_t)(*data>>(i*8));
        latch=false; if (busy_after_program) busy=true; return true;
    }
    assert(cmd==(permanent?0x20:0x21) && write && latch && !len && !(addr&(WR_SECTOR-1)));
    ++erases; if (!ignore_erase) memset(flash+addr,0xff,WR_SECTOR);
    latch=false; return true;
}
bool board_program_buffer(uint8_t command,uint32_t offset,
                          volatile const uint8_t *source,uint32_t length)
{
    assert(command==(permanent?0x02:0x12) && latch);
    assert(length && length<=64 && length<=64-(offset&63) && length<=256-(offset&255));
    assert(offset<WR_SIZE && length<=WR_SIZE-offset);
    if (buffer_fail) return false;
    programs++; buffered_programs++;
    if (length>max_count) max_count=length;
    last_address=offset;
    if (!ignore_program) for (uint32_t i=0;i<length;i++) flash[offset+i]&=source[i];
    latch=keep_wel;
    if (busy_after_program) busy=true;
    return true;
}
bool board_map_read(uint8_t opcode)
{
    assert(opcode==(permanent?0x03:0x13));
    ++map_calls;
    return map_ok;
}
bool board_read_mapped(uint32_t offset,uint8_t *destination,uint32_t length)
{
    assert(map_calls && length<=32 && offset<WR_SIZE && length<=WR_SIZE-offset);
    ++mapped_reads;
    memcpy(destination,flash+offset,length);
    if (map_corrupt && offset==0x01000000u) destination[7]^=1;
    return true;
}
static uint32_t run(uint32_t cmd,uint32_t offset,uint32_t len)
{
    m.command=cmd; m.offset=offset; m.length=len;
    return writer_execute(&m,buffer);
}
static void initialize(bool fixed4)
{
    reset(fixed4); assert(run(WR_INIT,0,0)==WR_DONE); assert(m.jedec==0xc2351a);
}
int main(void)
{
    reset(false);
    assert(run(WR_PROGRAM,0,1)==WR_NOT_READY);
    assert(run(0,0,1)==WR_ARGUMENT);
    initialize(false);
    assert(run(WR_PROGRAM,0,0)==WR_ARGUMENT);
    assert(run(WR_PROGRAM,WR_SIZE,1)==WR_ARGUMENT);
    assert(run(WR_PROGRAM,WR_SIZE-1,2)==WR_ARGUMENT);
    assert(run(WR_PROGRAM,1,UINT32_MAX)==WR_ARGUMENT);
    assert(run(WR_READ,0,WR_BUFFER_SIZE+1)==WR_ARGUMENT);
    assert(run(WR_ERASE,1,WR_SECTOR)==WR_ARGUMENT);
    assert(run(WR_ERASE,0,WR_SECTOR-1)==WR_ARGUMENT);
    assert(programs==0 && erases==0);

    reset(false); identity=0x3a81c2; assert(run(WR_INIT,0,0)==WR_ID);
    assert(run(WR_READ,0,1)==WR_NOT_READY);
    reset(false); init_ok=false; assert(run(WR_INIT,0,0)==WR_IO);
    reset(false); sf[0]=0; assert(run(WR_INIT,0,0)==WR_SFDP);
    reset(false); sf[132]=0; assert(run(WR_INIT,0,0)==WR_SFDP);
    reset(false); sf[128]&=(uint8_t)~0x40; assert(run(WR_INIT,0,0)==WR_SFDP);
    reset(false); put32(sf+64,0); assert(run(WR_INIT,0,0)==WR_SFDP);
    reset(false); sf[64+28]=16; assert(run(WR_INIT,0,0)==WR_SFDP);
    reset(false); sf[64+40]=0; assert(run(WR_INIT,0,0)==WR_SFDP);
    reset(false); sf[16]=0x81; assert(run(WR_INIT,0,0)==WR_SFDP);

    for (unsigned fixed4=0;fixed4<2;fixed4++) {
        initialize(fixed4!=0);
        for (unsigned i=0;i<20;i++) buffer[i]=(uint8_t)(i+1);
        assert(run(WR_PROGRAM,0x010000ff,20)==WR_DONE);
        assert(programs==4 && max_count==8 && m.progress==20);
        assert(last_address>0x00ffffff);
        assert(run(WR_VERIFY,0x010000ff,20)==WR_DONE);
        buffer[19]^=1;
        assert(run(WR_VERIFY,0x010000ff,20)==WR_MISMATCH && m.detail==0x01000112);
        memset(buffer,0,20);
        assert(run(WR_READ,0x010000ff,20)==WR_DONE);
        for (unsigned i=0;i<20;i++) assert(buffer[i]==i+1);
        assert(run(WR_ERASE,0x01000000,WR_SECTOR)==WR_DONE && erases==1);
        assert(m.progress==WR_SECTOR && flash[0x010000ff]==0xff);
    }
    initialize(false); flash[31]=0; buffer[31]=1;
    assert(run(WR_PROGRAM,0,32)==WR_NEEDS_ERASE && m.detail==31);
    assert(programs==0 && enables==0);
    initialize(false); buffer[0]=0; wel_fail=true;
    assert(run(WR_PROGRAM,0,1)==WR_PROTECTED && programs==0);
    assert(run(WR_PROGRAM,0,1)==WR_NOT_READY);
    initialize(false); buffer[0]=0; ignore_program=true;
    assert(run(WR_PROGRAM,0,1)==WR_MISMATCH && m.detail==0);
    assert(run(WR_READ,0,1)==WR_NOT_READY);
    initialize(false); flash[123]=0; ignore_erase=true;
    assert(run(WR_ERASE,0,WR_SECTOR)==WR_MISMATCH && m.detail==123 && m.progress==0);
    initialize(false); busy=true;
    assert(run(WR_PROGRAM,0,1)==WR_TIMEOUT && programs==0);
    assert(run(WR_READ,0,1)==WR_NOT_READY);
    initialize(false); buffer[0]=0; busy_after_program=true;
    assert(run(WR_PROGRAM,0,1)==WR_TIMEOUT && programs==1);
    assert(run(WR_READ,0,1)==WR_NOT_READY);
    reset(false); busy=true; assert(run(WR_INIT,0,0)==WR_TIMEOUT);
    initialize(false); io_fail=true; assert(run(WR_READ,0,1)==WR_IO);
    for (unsigned fixed4=0;fixed4<2;fixed4++) {
        initialize(fixed4!=0);
        flash[0]=0x42; flash[0x01000007]=0x5a; flash[WR_SIZE-1]=0x81;
        assert(run(WR_MAP,0,WR_SIZE)==WR_DONE);
        assert(m.reserved[1]==0x60000000u && map_calls==1 && mapped_reads==6);
        assert(programs==0 && erases==0 && enables==0);
        assert(run(WR_MAP,WR_SIZE-1,1)==WR_DONE);
        assert(run(WR_MAP,WR_SIZE-1,2)==WR_ARGUMENT);
        assert(run(WR_MAP,0,0)==WR_ARGUMENT);
        assert(run(WR_MAP,0,UINT32_MAX)==WR_ARGUMENT);
    }
    initialize(false); map_ok=false;
    assert(run(WR_MAP,0,WR_SIZE)==WR_IO && m.reserved[1]==0);
    initialize(false); map_corrupt=true;
    assert(run(WR_MAP,0,WR_SIZE)==WR_MISMATCH && m.detail==0x01000007u);
    assert(m.reserved[1]==0 && programs==0 && erases==0 && enables==0);
    for (unsigned fixed4=0;fixed4<2;fixed4++) {
        initialize(fixed4!=0);
        for (unsigned i=0;i<WR_BUFFER_SIZE;i++) buffer[i]=(uint8_t)(i*13+1);
        assert(run(WR_PROGRAM,0x01000000,WR_BUFFER_SIZE)==WR_DONE);
        assert(programs==512 && enables==512);
        initialize(fixed4!=0);
        for (unsigned i=0;i<WR_BUFFER_SIZE;i++) buffer[i]=(uint8_t)(i*13+1);
        assert(run(WR_PROGRAM_BUFFERED,0x01000000,WR_BUFFER_SIZE)==WR_DONE);
        assert(programs==64 && buffered_programs==64 && enables==64 && max_count==64);
        assert(run(WR_VERIFY,0x01000000,WR_BUFFER_SIZE)==WR_DONE);
        assert(m.progress==0); /* verify has no write progress */
        initialize(fixed4!=0);
        for (unsigned i=0;i<20;i++) buffer[i]=(uint8_t)i;
        assert(run(WR_PROGRAM_BUFFERED,0x010000ff,20)==WR_DONE);
        assert(programs==2 && max_count==19 && m.progress==20);
        initialize(fixed4!=0);
        buffer[0]=0x13;
        assert(run(WR_PROGRAM_BUFFERED,WR_SIZE-1,1)==WR_DONE);
        assert(flash[WR_SIZE-1]==0x13 && programs==1);
    }
    initialize(false);
    for (unsigned i=0;i<66;i++) buffer[i]=(uint8_t)(i+1);
    assert(run(WR_PROGRAM_BUFFERED,63,66)==WR_DONE && programs==3);
    assert(flash[62]==0xff && flash[129]==0xff);
    assert(run(WR_PROGRAM_BUFFERED,WR_SIZE-1,2)==WR_ARGUMENT);
    assert(run(WR_PROGRAM_BUFFERED,0,WR_BUFFER_SIZE+1)==WR_ARGUMENT);
    assert(run(WR_PROGRAM_BUFFERED,0,0)==WR_ARGUMENT);
    initialize(false); flash[31]=0; buffer[31]=1;
    assert(run(WR_PROGRAM_BUFFERED,0,32)==WR_NEEDS_ERASE && programs==0 && enables==0);
    initialize(false); buffer[0]=0; buffer_fail=true;
    assert(run(WR_PROGRAM_BUFFERED,0,1)==WR_IO && programs==0);
    assert(run(WR_PROGRAM_BUFFERED,0,1)==WR_NOT_READY);
    initialize(false); buffer[0]=0; keep_wel=true;
    assert(run(WR_PROGRAM_BUFFERED,0,1)==WR_PROTECTED && programs==1);
    initialize(false); buffer[0]=0; ignore_program=true;
    assert(run(WR_PROGRAM_BUFFERED,0,1)==WR_MISMATCH && programs==1);
    initialize(false); buffer[0]=0; busy_after_program=true;
    assert(run(WR_PROGRAM_BUFFERED,0,1)==WR_TIMEOUT && programs==1);
    puts("RAM writer fake SPI tests passed");
    return 0;
}
