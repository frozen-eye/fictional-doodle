#ifndef RAM_WRITER_BOARD_H
#define RAM_WRITER_BOARD_H
#include <stdbool.h>
#include <stdint.h>
/* CPU0 privileged execution from BTCM; IRQ/FIQ masked, CPU1/DMA stopped.
 * SPI flash must already be in 1S instruction mode and not in deep powerdown.
 * No code, vectors, stack, data, or other bus master may access xSPI mappings.
 * This API takes over xSPI0 and requires a power cycle before normal boot.
 */
bool board_init(void);
bool board_transfer(uint8_t command, uint32_t address, uint8_t address_length,
                    uint8_t dummy_cycles, uint8_t data_length,
                    uint64_t *data, bool write);
/* RZ/T2M memory-write combiner: <=64 bytes, confined to a 64-byte block.
 * Caller performs WREN/WEL before and waits for NOR WIP afterwards. */
bool board_program_buffer(uint8_t command, uint32_t offset,
                          volatile const uint8_t *source, uint32_t length);
/* Configure a read-only 1S-1S-1S four-byte memory window at 0x60000000.
 * CPU0 MPU/caches must stay disabled; no mapped access during flash mutation. */
bool board_map_read(uint8_t read_opcode);
bool board_read_mapped(uint32_t offset, uint8_t *destination, uint32_t length);
/* Conservative minimum delay for CPU0 <= 800 MHz; not a precise timebase. */
void board_delay_us(uint32_t microseconds);
#endif
