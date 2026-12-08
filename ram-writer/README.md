# RSK+RZ/T2M IC21 RAM flash writer

Experimental standalone CPU0 writer for the xSPI0 CS0 NOR at mapped address
`0x60000000`, JEDEC `C2 35 1A` (IC21 MX25UR51245G, 64 MiB). It supports
probe, direct read, 4 KiB sector erase, program and byte verification. No
Renesas FSP runtime, libc, GDB, Ozone or J-Link GDB Server is linked or used.
OpenOCD with `jlink`, `armv8r`, `read_memory`, `write_memory`, `get_reg` and
`aarch64 mrc` support is required; Python 3.9+ uses only the standard library.

ARM cross-build and fake flash/transport tests passed. Hardware reports confirm
CPU preparation, IC21 identification/SFDP validation and a 256-byte read on
RSK+RZ/T2M through J-Link OB and WSL. **Erase/program operations and a full
flash backup have not been validated on hardware.** Initial hardware work must first establish
CPU0 startup and non-destructive probe/read, then test a disposable sector.
The included OpenOCD configuration comes from the existing CPU0 attach setup;
its earlier attach validation does not validate this writer's download path.

## Build

From the repository root, with the GNU Arm toolchain on PATH:

```sh
export FSP_ROOT=/path/to/rz-fsp/rzt
bash ram-writer/build.sh
```

For a toolchain outside PATH, set `CROSS_COMPILE` to its absolute executable
prefix, including the final `arm-none-eabi-`. Obtain headers from the official [Renesas RZ FSP repository](https://github.com/renesas/rz-fsp),
using its `rzt` directory as `FSP_ROOT`. An older FSP layout may instead have
`rz/` directly at the checkout root. The optional first argument of
`build.sh` sets the output directory. Default artifacts are
`ram-writer/build/ram-writer.{elf,bin,map}`. `FSP_ROOT` only supplies the vendor
`R9A07G074.h` register layout; this does not build or change the FSP checkout.
The linker warns about RWX RAM, which is intentional for the standalone image.
The wrapper invokes CMake; see the root README for direct CMake and native CTest
commands. No cross-compiled model test is run as a host executable.

## Prepare the board

1. With board power off, open J9 and connect J10 USB for the onboard J-Link OB.
   Use the IC21/xSPI0 CS0 board routing. Flash RESET0 must be deasserted, and
   flash must be in ordinary SPI instruction mode, awake and not suspended.
2. Obtain debug access and use a verified board setup to leave CPU0 in SVC
   (EL1) mode, little-endian, BTCM enabled at `0x00100000`, with SCTLR M/C/I
   clear. These are prerequisites, not actions performed by this tool. An
   arbitrary running FSP application normally does not satisfy all of them.
   No automatic reset/EL2 transition or authentication sequence is supplied.
   For an already stopped Cortex-R52 in SVC mode, the CP15-only preparation
   command below can disable MPU/caches before downloading the writer. Do not clear active caches without the appropriate
   clean/invalidate sequence for the running firmware.
3. Keep CPU1 stopped, disable watchdogs, and stop DMA/peripherals that can access xSPI or the
   writer's RAM. The tool takes over CPU0, its BTCM and xSPI0; it cannot resume
   the interrupted application. Hardware breakpoints/watchpoints must be
   removed. A power cycle is required before normal boot.

The host checks SVC, SCTLR M/C/I, and the BTCM base/access bits **before**
downloading. It cannot establish CPU1/DMA quiescence, RESET0, debug permission,
flash protocol state or EL2 restrictions; `--exclusive-board` acknowledges
these board prerequisites. Rejection of a state check must be resolved through
a board-specific setup, not by bypassing that check.

## Start OpenOCD

Run from the repository root in one terminal:

```sh
openocd -s ram-writer/openocd -f rsk-rzt2m-jlink-ob.cfg
```

Close other probe applications first. USB access requires the appropriate
udev/Windows driver setup; WSL needs USB forwarding. The configuration selects
CPU0 on AP1, SWD at 1 MHz, and does not reset or halt automatically. Tcl RPC
port 6666 must be reachable by the local client. Keep it restricted to trusted
local connections. GDB is not required.

## Prepare CPU0 when MPU/caches are enabled

With OpenOCD running and exclusive board prerequisites satisfied:

```sh
python3 ram-writer/flash_writer.py --host 127.0.0.1 \
  --exclusive-board prepare-cpu
```

This command requires no writer binary. It checks SVC and Cortex-R52 MIDR,
discovers bounded cache geometry through CLIDR/CCSIDR, issues DCCISW and
explicit barriers, clears only SCTLR M/C/I, invalidates the instruction cache
and branch predictor, and checks SCTLR readback. It preserves unrelated SCTLR
bits and CSSELR. Cortex-R52 D-cache is write-through; barriers still drain
buffered stores and maintenance removes stale lines. CPU0 stays halted: no
firmware instruction, RAM download or flash operation is requested.

**After success, stop OpenOCD with Ctrl-C and start it again with the same
configuration, without resetting or power-cycling the board.** Do not resume
application firmware. OpenOCD caches SCTLR at debug entry; a fresh server is
needed to capture the prepared state before memory downloads/resume. The
writer startup checks remain mandatory. If restart restores the old state,
run preparation again in that fresh session and restart once more; a failed
preflight must never be bypassed.

The preparation sequence is source-reviewed, fake-transport tested and
reported successful on RSK+RZ/T2M: SCTLR changed from 0x30c5183d to
0x30c50838, and a subsequent probe succeeded after restarting OpenOCD. If any CP15 operation fails, stop and
inspect the log. Partial preparation is not rolled back; leave CPU0 halted.
Power-cycle to abandon the session and return to normal board startup.

## Probe and save a backup

In another terminal, from the same directory:

```sh
python3 ram-writer/flash_writer.py \
  --writer ram-writer/build/ram-writer.bin --exclusive-board probe

python3 ram-writer/flash_writer.py \
  --writer ram-writer/build/ram-writer.bin --exclusive-board \
  read --offset 0x60000000 --length 0x04000000 backup.bin
```

Each invocation downloads a fresh RAM writer and initializes the controller.
This changes RAM and peripheral state even for probe/read. A probe checks the
exact JEDEC identity and SFDP command/geometry profile. Unknown profiles return
`WR_SFDP` before any erase or program; they need actual SFDP evidence and a
profile/parser update. No guessed erase opcode fallback is provided.

## Program an existing boot image

The following command is destructive: it erases the sectors covered by
`image.bin`, writes its bytes, then verifies them. Offset must be 4 KiB aligned
when `--erase` is used. **The unused tail of the final sector is also erased.**
Existing bytes in that tail are not preserved. Back up or include them in the
input image if needed.

```sh
python3 ram-writer/flash_writer.py \
  --writer ram-writer/build/ram-writer.bin --exclusive-board \
  program --offset 0x60000000 --erase image.bin
```

Offsets may be relative (`0`) or mapped (`0x60000000`). Without `--erase`,
programming permits only existing `1` bits to become `0`; a request requiring
`0 -> 1` is rejected before that 4 KiB chunk is written. Earlier chunks may
already have been written if a later chunk fails. There is no transaction or
rollback. Programming uses up to 8 bytes per command, deliberately favoring a
small auditable command path over speed.

This writer transports raw bytes; it does not generate Renesas ROM boot
parameters or convert an arbitrary application ELF into a bootable image.
Use an already correctly assembled flash boot image at its intended offset.

Separate erase and verification examples:

```sh
python3 ram-writer/flash_writer.py \
  --writer ram-writer/build/ram-writer.bin --exclusive-board \
  erase --offset 0x60000000 --length 0x1000

python3 ram-writer/flash_writer.py \
  --writer ram-writer/build/ram-writer.bin --exclusive-board \
  verify --offset 0x60000000 image.bin
```

The host leaves CPU0 halted after success, timeout, interruption or error,
where communication permits. A host timeout does not cancel an in-progress
NOR operation: the chip may continue erase/program while CPU0 is halted.
Do not immediately power off or reset a busy flash. Allow its specified
maximum operation time and re-probe before deciding what to retry. The host
request timeout defaults to 30 seconds; `--timeout` overrides it. CPU0 polling
budgets are also bounded, based on conservative software delays rather than a
calibrated hardware timer. Long halt intervals can exhaust host time before
the target polling budget.

## Layout and ABI

All locations are inside CPU0's 64 KiB BTCM. The original running firmware is
destroyed in these ranges:

| Region | Address |
| --- | --- |
| ARM vector entry / binary start | `0x00102000` |
| Code, literals, BSS | below `0x0010C000` |
| Descending SVC stack | `0x0010C000..0x0010CFFF` |
| 64-byte mailbox | `0x0010D000` |
| 4096-byte staging buffer | `0x0010E000..0x0010EFFF` |

The mailbox consists of sixteen little-endian 32-bit words:
`magic=0x525A4657`, `version=1`, command, status, flash offset, length,
JEDEC (`0xC2351A`), detail (absolute flash offset of mismatch), progress,
and seven extension words. Extension word 0 (mailbox index 9) advertises
capabilities: bit 0 enables command 6. Extension word 1 (mailbox index 10)
returns the mapped base only after map validation succeeds. Commands are
init=1, erase=2, program=3, verify=4,
read=5, map-read=6. Status is idle=0, busy=1, done=2. Errors `0x100..0x108` are invalid
argument, not initialized, I/O, wrong ID, unsupported SFDP, timeout, write
protection/WEL failure, needs erase, mismatch (see `writer.h`).

The host halts CPU0 before touching staging/mailbox, publishes parameters
and BUSY, then resumes. It halts/resumes between status polls. The writer uses
barriers before publishing completion. Program/erase verification continues to
use direct SPI reads. The new bulk read path uses mapped memory with CPU caches disabled and controller prefetch
disabled, after comparing selected mapped samples against direct SPI data.
A failure during mutation invalidates initialization;
reinitialization is required before further requests. Protection bits are
never cleared and nonvolatile flash configuration registers are never written.

SFDP supports uniform 64 MiB parts with 256-byte pages: either permanent
four-byte addressing using `03/02/20`, or advertised 4-byte read/program/erase
instructions `13/12/21` through 4BAIT. Nonuniform sector-map tables are rejected.
The backend takes over xSPI0 pins/module and selects a conservative clock
(/64, /3 base); it leaves the flash RESET0 pin inherited from board startup.

## Verification

```sh
bash ram-writer/test.sh
```

Tests use an in-memory NOR/SFDP model and simulated Tcl transport. They cover
bounds, alignment, page crossing above 16 MiB, forbidden bit transitions,
identity/profile rejection, protection and timeout errors, direct read/verify,
chunk tails, startup preconditions, polling, Tcl framing and interruption.
These tests do not model electrical behavior, controller timing or instruction
execution on Cortex-R52.

Register/startup references: the local FSP `R9A07G074.h`,
`startup_core.c`, `bsp_clocks.c`, and `r_ioport.c`. SFDP table semantics were
cross-checked against the [Linux SPI NOR SFDP parser](https://github.com/torvalds/linux/blob/master/drivers/mtd/spi-nor/sfdp.c).
Boot-image formation: [Renesas Device Setup Guide for Flash Boot](https://www.renesas.com/en/document/apn/rzt2-rzn2-device-setup-guide-flash-boot).

CPU-preparation references: [Arm Cortex-R52 TRM](https://documentation-service.arm.com/static/66548bea4072745e25d843bc)
and the [OpenOCD SCTLR/memory-access implementation](https://github.com/openocd-org/openocd/blob/master/src/target/aarch64.c).

## Bulk read mode and progress

The default `read --read-mode mapped` uses command 6 to configure a read-only
CS0 map at `0x60000000` using the SFDP-selected single-lane, four-byte-address
read command. It keeps the existing conservative xSPI clock, disables XIP
continuation, prefetch and write combining, and clears the controller read
buffer. It compares 32-byte samples at zero, across the 16 MiB boundary, at
the end of flash, and at the requested edges against direct command reads.
Failure prevents host reads; there is no silent fallback. Sample validation
is not an exhaustive correctness check of all flash bytes.

CPU0 then remains halted while OpenOCD reads aligned 32-bit words in blocks
of up to 16 KiB. Unaligned edges use exact byte reads. The host writes and
flushes completed blocks immediately, prints bytes/percentage, average KiB/s
and ETA about once a second, and reports incomplete output on error/Ctrl-C.
Memory usage is bounded by the transfer block instead of the full flash size.
The RPC socket has a five-second timeout; `--timeout` controls writer request
polling, not each socket operation. A slow/stalled mapped access fails clearly.

Use the unchanged direct SPI path to compare data:

```sh
python3 ram-writer/flash_writer.py \
  --writer ram-writer/build/ram-writer.bin --exclusive-board \
  read --offset 0x60000000 --length 0x1000 --read-mode direct direct.bin
python3 ram-writer/flash_writer.py \
  --writer ram-writer/build/ram-writer.bin --exclusive-board \
  read --offset 0x60000000 --length 0x1000 --read-mode mapped mapped.bin
cmp direct.bin mapped.bin
```

Repeat at `0x60FFFFF0` with length `0x40` and at `0x63FFF000` with length
`0x1000` before trusting a full backup. Direct mode still issues SPI commands
in at most 8-byte pieces, but its staging-buffer download now also uses word
bursts. Rebuild the firmware after pulling this change; the host checks the
capability bit and reports a clear rebuild/direct-mode instruction for old
images. No firmware ABI addresses or erase/program opcodes were changed.

The 16 KiB transport test uses one memory RPC versus the previous 64 byte-list
RPCs for the same payload. This is a deterministic request-count comparison,
not a measured hardware speedup. Mapped reading remains unverified on hardware.
