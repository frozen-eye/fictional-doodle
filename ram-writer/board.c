#include "board.h"
#include <stddef.h>
/* Use the vendor register layout only: no FSP runtime or CMSIS core linkage. */
#define __I volatile const
#define __O volatile
#define __IO volatile
#include "R9A07G074.h"

#define POLL_LIMIT 1000000U
#define XSPI0_MODULE_BIT (1U << 4)
#define PROTECT_KEY 0xa500U

static void barrier(void)
{
    __asm__ volatile ("dsb sy\n isb sy" ::: "memory");
}

static bool wait_clear(volatile const uint32_t *reg, uint32_t mask)
{
    for (uint32_t count = 0; count < POLL_LIMIT; ++count)
        if ((*reg & mask) == 0U) return true;
    return false;
}

void board_delay_us(uint32_t microseconds)
{
    while (microseconds-- != 0U)
        for (uint32_t count = 0; count < 800U; ++count)
            __asm__ volatile ("nop");
}

static void pin_config(uint32_t port, uint32_t pin)
{
    /* IC21 uses PFC 0 in the safety port region, matching ic21_flash.c. */
    const uint32_t shift = pin * 4U;
    R_PTADR->RSELP[port] &= (uint8_t) ~(1U << pin);
    R_PORT_SR->PFC[port] &= ~(0xfU << shift);
    volatile uint32_t *drive = pin < 4U ? &R_PORT_SR->DRCTL[port].L : &R_PORT_SR->DRCTL[port].H;
    const uint32_t drive_shift = (pin & 3U) * 8U;
    *drive = (*drive & ~(0x3fU << drive_shift)) | (0x22U << drive_shift);
    R_PORT_SR->PMC[port] |= (uint8_t) (1U << pin);
}

bool board_init(void)
{
    const uint16_t old_ns = R_RWP_NS->PRCRN;
    const uint16_t old_s = R_RWP_S->PRCRS;
    const bool active = (R_SYSC_NS->MSTPCRA & XSPI0_MODULE_BIT) == 0U &&
                        (R_SYSC_NS->MRCTLA & XSPI0_MODULE_BIT) == 0U;
    if (active && (!wait_clear(&R_XSPI0->CDCTL0, R_XSPI0_CDCTL0_TRREQ_Msk) ||
                   !wait_clear(&R_XSPI0->COMSTT, R_XSPI0_COMSTT_MEMACC_Msk |
                                                       R_XSPI0_COMSTT_WRBUFNE_Msk)))
        return false;

    /* CGC, module stop/reset, GPIO; restore protection state afterwards. */
    R_RWP_NS->PRCRN = (uint16_t) (PROTECT_KEY | old_ns | 7U);
    R_RWP_S->PRCRS = (uint16_t) (PROTECT_KEY | old_s | 7U);
    pin_config(14U, 6U);
    pin_config(14U, 7U);
    pin_config(15U, 0U);
    pin_config(15U, 1U);
    pin_config(15U, 2U);
    pin_config(15U, 7U);
    /* RESET0 pin is intentionally left as configured by board startup. */

    R_SYSC_NS->MSTPCRA |= XSPI0_MODULE_BIT;
    (void) R_SYSC_NS->MSTPCRA;
    /* Divide by 64 (FSEL=6), /3 base: <=12.5 MHz on supported board clocks. */
    R_SYSC_NS->SCKCR = (R_SYSC_NS->SCKCR &
                          ~(R_SYSC_NS_SCKCR_FSELXSPI0_Msk | R_SYSC_NS_SCKCR_DIVSELXSPI0_Msk)) | 6U;
    for (uint32_t count = 0U; count < 30U; ++count) (void) R_SYSC_NS->SCKCR;
    R_SYSC_NS->MSTPCRA &= ~XSPI0_MODULE_BIT;
    for (uint32_t count = 0U; count < 5U; ++count) (void) R_XSPI0->CSSCTL;
    R_SYSC_NS->MRCTLA &= ~XSPI0_MODULE_BIT;
    for (uint32_t count = 0U; count < 3U; ++count) (void) R_SYSC_NS->MRCTLA;
    R_RWP_NS->PRCRN = (uint16_t) (PROTECT_KEY | (old_ns & 0xffU));
    R_RWP_S->PRCRS = (uint16_t) (PROTECT_KEY | (old_s & 0xffU));

    R_XSPI0->LIOCFGCS[0] = 7U << R_XSPI0_LIOCFGCS_CSMIN_Pos;
    R_XSPI0->CDCTL0 = 0U;
    barrier();
    /* No flash reset/configuration write: caller checks JEDEC ID and WIP. */
    return (R_SYSC_NS->SCKCR & (R_SYSC_NS_SCKCR_FSELXSPI0_Msk |
                                      R_SYSC_NS_SCKCR_DIVSELXSPI0_Msk)) == 6U &&
           (R_SYSC_NS->MSTPCRA & XSPI0_MODULE_BIT) == 0U &&
           (R_SYSC_NS->MRCTLA & XSPI0_MODULE_BIT) == 0U &&
           (R_XSPI0->LIOCFGCS[0] & R_XSPI0_LIOCFGCS_PRTMD_Msk) == 0U;
}

bool board_transfer(uint8_t command, uint32_t address, uint8_t address_length,
                    uint8_t dummy_cycles, uint8_t data_length,
                    uint64_t *data, bool write)
{
    if (address_length > 4U || data_length > 8U || dummy_cycles > 63U ||
        (data_length != 0U && data == NULL) ||
        !wait_clear(&R_XSPI0->CDCTL0, R_XSPI0_CDCTL0_TRREQ_Msk))
        return false;
    R_XSPI0->CDCTL0 = 0U;
    R_XSPI0->INTC = R_XSPI0_INTC_CMDCMPC_Msk;
    R_XSPI0->BUF[0].CDT = 1U | ((uint32_t) address_length << 2U) |
                         ((uint32_t) data_length << 5U) |
                         ((uint32_t) dummy_cycles << 9U) |
                         ((uint32_t) write << 15U) | ((uint32_t) command << 24U);
    R_XSPI0->BUF[0].CDA = address;
    if (write && data != NULL)
    {
        R_XSPI0->BUF[0].CDD0 = (uint32_t) *data;
        R_XSPI0->BUF[0].CDD1 = (uint32_t) (*data >> 32U);
    }
    barrier();
    R_XSPI0->CDCTL0 = R_XSPI0_CDCTL0_TRREQ_Msk;
    for (uint32_t count = 0; count < POLL_LIMIT; ++count)
    {
        if ((R_XSPI0->INTS & R_XSPI0_INTS_CMDCMP_Msk) != 0U)
        {
            if (!write && data != NULL)
                *data = ((uint64_t) R_XSPI0->BUF[0].CDD1 << 32U) | R_XSPI0->BUF[0].CDD0;
            R_XSPI0->INTC = R_XSPI0_INTC_CMDCMPC_Msk;
            barrier();
            return true;
        }
    }
    return false;
}

bool board_map_read(uint8_t read_opcode)
{
    if ((read_opcode != 0x03U && read_opcode != 0x13U) ||
        !wait_clear(&R_XSPI0->CDCTL0, R_XSPI0_CDCTL0_TRREQ_Msk) ||
        !wait_clear(&R_XSPI0->COMSTT, R_XSPI0_COMSTT_MEMACC_Msk |
                                        R_XSPI0_COMSTT_WRBUFNE_Msk))
        return false;
    R_XSPI0->CSSCTL_b.CS0SIZE = 0x3fU; /* 64 MiB */
    R_XSPI0->LIOCFGCS[0] = 7U << R_XSPI0_LIOCFGCS_CSMIN_Pos;
    /* SPI format, four address bytes; zero the mapped bus-address high nibble.
     * SPI command bytes occupy RDCMD[15:8] in this format. */
    R_XSPI0->CSa[0].CMCFG0 = (3U << R_XSPI0_CSa_CMCFG0_ADDSIZE_Pos) |
                            (0xf0U << R_XSPI0_CSa_CMCFG0_ADDRPEN_Pos);
    R_XSPI0->CSa[0].CMCFG1 = (uint32_t)read_opcode << 8;
    R_XSPI0->CSa[0].CMCFG2 = 0U;
    R_XSPI0->CMCTL = 0U; /* no XIP continuation state */
    R_XSPI0->BMCFG = 0U; /* no prefetch or write combining */
    R_XSPI0->BMCTL0 = 1U; /* CS0 read-only, CS1 disabled */
    R_XSPI0->BMCTL1 = R_XSPI0_BMCTL1_PBUFCLR_Msk;
    barrier();
    return wait_clear(&R_XSPI0->BMCTL1, R_XSPI0_BMCTL1_PBUFCLR_Msk);
}

bool board_read_mapped(uint32_t offset, uint8_t *destination, uint32_t length)
{
    if (destination == NULL || offset > 0x04000000U ||
        length > 0x04000000U - offset)
        return false;
    volatile const uint8_t *source = (volatile const uint8_t *)(uintptr_t)(0x60000000U + offset);
    for (uint32_t i = 0; i < length; ++i) destination[i] = source[i];
    barrier();
    return true;
}


bool board_program_buffer(uint8_t command, uint32_t offset,
                          volatile const uint8_t *source, uint32_t length)
{
    const uint32_t pending = R_XSPI0_COMSTT_MEMACC_Msk | R_XSPI0_COMSTT_WRBUFNE_Msk;
    if (source == NULL || length == 0 || length > 64 || offset >= 0x04000000U ||
        length > 0x04000000U-offset || length > 64U-(offset & 63U) ||
        (command != 0x02U && command != 0x12U) ||
        !wait_clear(&R_XSPI0->CDCTL0, R_XSPI0_CDCTL0_TRREQ_Msk) ||
        !wait_clear(&R_XSPI0->COMSTT, pending))
        return false;

    /* Standalone 1S-1S-1S writes; do not rely on an inherited memory map. */
    R_XSPI0->CSSCTL_b.CS0SIZE = 0x3fU;
    R_XSPI0->LIOCFGCS[0] = 7U << R_XSPI0_LIOCFGCS_CSMIN_Pos;
    R_XSPI0->CSa[0].CMCFG0 = (3U << R_XSPI0_CSa_CMCFG0_ADDSIZE_Pos) |
                            (0xf0U << R_XSPI0_CSa_CMCFG0_ADDRPEN_Pos);
    R_XSPI0->CSa[0].CMCFG2 = (uint32_t)command << 8;
    R_XSPI0->CMCTL = 0U;
    /* RZ/T2M supports a 64-byte combiner: MWRSIZE=0x0f, MWRCOMB=1.
     * WRMD=0 permits feeding the buffer; prefetch remains disabled. */
    R_XSPI0->BMCFG = R_XSPI0_BMCFG_MWRCOMB_Msk |
                     (0x0fU << R_XSPI0_BMCFG_MWRSIZE_Pos);
    R_XSPI0->BMCTL0 = 3U;
    barrier();
    uintptr_t address = 0x60000000U+offset;
    if (((offset | length) & 3U) == 0U) {
        volatile uint32_t *destination = (volatile uint32_t *)address;
        for (uint32_t i=0; i<length; i+=4) {
            uint32_t value=(uint32_t)source[i] | (uint32_t)source[i+1]<<8 |
                           (uint32_t)source[i+2]<<16 | (uint32_t)source[i+3]<<24;
            destination[i/4]=value;
        }
    } else {
        volatile uint8_t *destination = (volatile uint8_t *)address;
        for (uint32_t i=0; i<length; i++) destination[i]=source[i];
    }
    __asm__ volatile ("dsb sy" ::: "memory");
    if (length < 64U) {
        /* Drain posted bridge writes before requesting a partial-buffer push. */
        for (uint32_t i=0; i<5; i++) (void)R_XSPI0->COMCFG;
        R_XSPI0->BMCTL1 = R_XSPI0_BMCTL1_MWRPUSH_Msk;
    }
    barrier();
    /* Completion levels remain reliable if the debugger halted CPU0 during
     * the transaction: do not require observing a transient MEMACC pulse. */
    bool complete=wait_clear(&R_XSPI0->COMSTT, pending);
    R_XSPI0->BMCTL0 = 1U; /* close the mapped write window, even on timeout */
    barrier();
    return complete;
}
