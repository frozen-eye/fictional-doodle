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
2. Obtain debug access and leave CPU0 in privileged EL1, little-endian, with
   BTCM enabled at `0x00100000`. The default managed mode prepares SCTLR M/C/I
   automatically and restarts OpenOCD before download. No automatic board
   reset, EL2 transition, debug authentication, CPU1/DMA or watchdog shutdown
   is implemented. External-server mode requires the verified manual
   MPU/cache preparation sequence below.
3. Keep CPU1 stopped, disable watchdogs, and stop DMA/peripherals that can access xSPI or the
   writer's RAM. The tool takes over CPU0, its BTCM and xSPI0; it cannot resume
   the interrupted application. Hardware breakpoints/watchpoints must be
   removed. A power cycle is required before normal boot.

The host checks privileged EL1, SCTLR M/C/I, and the BTCM base/access bits **before**
downloading. It cannot establish CPU1/DMA quiescence, RESET0, debug permission,
flash protocol state or EL2 restrictions; `--exclusive-board` acknowledges
these board prerequisites. Rejection of a state check must be resolved through
a board-specific setup, not by bypassing that check.

## Managed OpenOCD (default)

The Python CLI starts a local OpenOCD subprocess using the bundled attach-only
configuration, prepares CPU0 through CP15, shuts down/restarts the server to
refresh its SCTLR snapshot, rechecks privileged EL1/SCTLR/BTCM, and only then downloads
the RAM writer and performs the selected operation. CPU0 stays halted across
the restart; no reset command is issued. It halts CPU0 and stops its server
after success/error/Ctrl-C where communication permits. No separate terminal
or manual `prepare-cpu` step is required.

The defaults are `openocd` on PATH, the bundled
`openocd/rsk-rzt2m-jlink-ob.cfg`, local Tcl port 6666, disabled GDB/Telnet
listeners, and an append-only `openocd-rzt2m.log` in the current directory.
Options before the subcommand:

- `--openocd /absolute/path/to/openocd`: executable path only.
- `--openocd-config /path/to/board.cfg`: custom attach-only configuration;
  it must not reset/resume the CPU on startup. Its directory is added to the
  script search path, so relative `source [find ...]` helpers work there.
- `--openocd-log /path/to/log`: separate log file, never the input/output image.
- `--server-timeout 15`: bounded startup/shutdown wait in seconds.
- `--host 127.0.0.1 --port 6666`: local Tcl endpoint. Managed mode only accepts
  localhost/loopback; use external mode for a remote server.

An existing listener is queried for its OpenOCD version and selected target
`rzt2m.cpu0`. Only after both checks succeed does the script halt that target
and send `shutdown`; it waits for the port to close before launching its own
server. Unknown services/targets are left running. Newly launched servers
must also return a per-invocation session marker before use. Cleanup uses
`shutdown`, with terminate/kill only as a timeout fallback for the exact child
created by this invocation. There is no global process-name/PID killing.

The existing CP15 preparation and subsequent manual probe were reported
successful on RSK+RZ/T2M. The new automation passed real TCP/subprocess fixture
tests and an actual xPack OpenOCD dummy/noinit lifecycle check without USB.
Full automatic board operation is still unverified. If a custom configuration
restores M/C/I during shutdown, preparation is retried once; persistent state
restoration or any other preflight failure stops before RAM/flash access.

Close other probe applications first. USB access requires appropriate
udev/Windows driver setup; WSL needs USB forwarding. Do not use another debug
client concurrently. The script does not reset or restore the interrupted
firmware. A power cycle is required before normal boot after the operation.

## External/manual OpenOCD

Use `--external-openocd` to preserve an externally controlled server or connect
to a remote host. This mode does not start/stop/restart OpenOCD or implicitly
prepare CPU0. The strict startup checks still apply.

Start the server manually in one terminal:

```sh
openocd -s ram-writer/openocd -f rsk-rzt2m-jlink-ob.cfg
```

Prepare CPU0 if SCTLR M/C/I is enabled:

```sh
python3 ram-writer/flash_writer.py --external-openocd \
  --host 127.0.0.1 --exclusive-board prepare-cpu
```

This CP15-only command checks privileged EL1/MIDR and bounded CLIDR/CCSIDR geometry,
cleans/invalidates by set/way, issues explicit barriers, disables SCTLR M/C/I,
invalidates instruction/branch state, and verifies readback. It never requests
RAM transfers, flash commands or firmware execution. Cortex-R52 D-cache is
write-through; barriers drain buffered stores and maintenance discards stale
contents. On the reported board, SCTLR changed from `0x30c5183d` to `0x30c50838`.

After success, stop that external server with Ctrl-C and start it again with
the same configuration, without resetting or power-cycling the board. Do not
resume application firmware: OpenOCD must capture the prepared SCTLR snapshot.
Then run the operation with the external flag:

```sh
python3 ram-writer/flash_writer.py --external-openocd \
  --writer ram-writer/build/ram-writer.bin --exclusive-board probe
```

In managed mode, `prepare-cpu` performs this restart automatically and exits
without downloading an image. All remaining examples use managed mode.

## Probe and save a backup

In another terminal, from the same directory:

```sh
python3 ram-writer/flash_writer.py \
  --writer ram-writer/build/ram-writer.bin --exclusive-board probe

python3 ram-writer/flash_writer.py \
  --writer ram-writer/build/ram-writer.bin --exclusive-board \
  read --offset 0x60000000 --length 0x04000000 backup.bin
```

Each managed invocation prepares CPU0/restarts OpenOCD, downloads a fresh RAM
writer and initializes the controller.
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
rollback. Buffered programming uses up to 64 bytes per command. The explicit direct
mode retains the original up-to-8-byte commands.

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
capabilities: bit 0 enables command 6; bit 1 enables command 7. Extension word 1 (mailbox index 10)
returns the mapped base only after map validation succeeds. Commands are
init=1, erase=2, program=3, verify=4,
read=5, map-read=6, buffered-program=7. Status is idle=0, busy=1, done=2. Errors `0x100..0x108` are invalid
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

## Flash-operation progress and WSL2 diagnostics

Erase, program and verify now display separate progress bars with transferred
bytes, average rate and ETA. The erase total includes any rounded final sector.
Program/erase completion is only emitted after the target reports DONE.
Mailbox progress allows updates within a request; stale progress is cleared
before publishing BUSY. A nearly complete busy request remains below 100%.
Logs/non-TTY stderr get periodic complete lines instead of cursor updates.

TCP connect errors identify the endpoint; RPC timeout/reset errors identify the
command, close the uncertain stream and do not retry an erase/program. CLI
errors include the current operation phase and managed log path. WSL2 on the
tested PX13 timed out connecting to free port 6666 despite a successful local
bind. Port discovery/closure and startup readiness now use local bind checks
before attempting any TCP handshake. A busy unidentified service is never
force-killed.

Recovery accepts privileged EL1 SVC/System/FIQ/IRQ/Abort/Undefined modes, still
requiring the R52 identity, prepared SCTLR and enabled BTCM. The host sets
CPSR to SVC before RAM entry. User and HYP/EL2 remain unsupported. The updated
client was verified with automatic probe from an existing Undefined Instruction
handler on the board, then direct reading and verifying 256 bytes without
changing flash. Actual erase/program were not run during this diagnosis.

## Buffered writes (RZ/T2M)

Rebuild the ARM image before using the default buffered program mode. It is
advertised by mailbox capability bit 1 and uses command 7; command 3 remains
the legacy direct mode. The host checks support before any `--erase` request
and never silently falls back after a mutating failure.

```sh
python3 ram-writer/flash_writer.py \
  --writer build/arm/ram-writer.bin --exclusive-board \
  program --offset 0x60000000 --program-mode buffered --erase image.bin
```

The initial 256-byte-per-command proposal was revised after checking the
[official Renesas RZ/T QSPI driver documentation](https://renesas.github.io/rzt-fsp/group___x_s_p_i___q_s_p_i.html):
RZ/T2M permits up to 64 bytes per write. The freestanding backend configures
single-lane four-byte mapped writes with a 64-byte combiner (MWRCOMB=1,
MWRSIZE=0x0F), keeps prefetch/XIP off, and uses an explicit push for a partial
buffer after DSB and the prescribed register-read settling delay. All chunks
are confined to a 64-byte block and a 256-byte NOR page. Aligned chunks use
word stores; unaligned/tail chunks use byte stores without padding or touching
adjacent bytes. The mapped write permission is closed after the bounded
MEMACC/WRBUFNE completion wait, also on failure. Completion uses levels rather
than requiring observation of a transient busy pulse during debugger halts.

Each chunk has WREN/WEL checking before the operation and bounded NOR WIP
polling plus WEL-consumption checking after it. Direct reads preflight the
entire request for 0-to-1 transitions and verify its bytes independently after
programming. A timeout may leave an on-device write in progress; no automatic
retry or rollback is attempted. Status/configuration protection bits are not
changed. The SPI frequency is unchanged; this is not quad programming.

On the model, aligned 4 KiB needs 64 program cycles instead of 512, and a
256-byte page needs four instead of 32. This is a command-count comparison,
not a measured hardware throughput multiplier. The ARM image cross-builds
and fake-NOR tests pass including ignored/protected writes, WEL not consumed,
bridge failure, WIP timeout, unaligned boundaries, last flash byte and both
SFDP addressing profiles. The user subsequently completed buffered erase/program
of a 42,060-byte image. A read-only verification matched the entire image.

### Host transport performance

Aligned staging uploads now use bounded 32-bit OpenOCD writes, with exact byte
writes for unaligned edges. On the board, uploading 4 KiB to staging RAM took
0.163 seconds versus 13.606 seconds with byte writes; RAM readback matched.
Request publication/resume and halt/mailbox-read/conditional-resume each use
one Tcl RPC. Only a valid BUSY mailbox resumes; errors and completion stay
halted. Poll intervals increase from 50 ms to 250 ms to give the CPU more
running time. Timeouts explicitly halt a resumed BUSY operation.

Full read-only verification of the 42,060-byte image measured 11.3 KiB/s
(about 3.6 seconds), versus the previous reported 0.3 KiB/s. This is a host-only
change and does not require rebuilding an already buffered-capable ARM image.
The SPI protocol and 64-byte program-command limit are unchanged. Whole-image
programming speed with this transport has not yet been measured.
