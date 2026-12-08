# RZ/T2M xSPI NOR RAM Flash Writer

Standalone RAM flash writer for Renesas RSK+RZ/T2M IC21 xSPI NOR using
OpenOCD and J-Link OB. A Python CLI supports flash identification, read,
4 KiB sector erase, programming and verification.

## Status

Experimental. ARM cross-build and 71 Python tests plus a fake-NOR C suite pass.
CPU preparation, JEDEC/SFDP probe and a 256-byte read have been reported
successful on hardware. The user completed buffered erase/program of a 42,060-byte
image; subsequent read-only verification matched the complete image. Full-flash
reads remain unverified.
Bulk reads now use a read-only xSPI map and 16 KiB OpenOCD word transfers,
with incremental output and progress/rate reporting. This new mapped path
needs hardware validation; direct SPI reads remain available for comparison.

## Build and test

Requires GNU Arm Embedded GCC and the Renesas RZ/T FSP register headers.
The FSP runtime is not linked. See the [complete guide](ram-writer/README.md)
for header setup, board prerequisites and OpenOCD installation requirements.

```sh
cmake -S . -B build/arm \
  -DCMAKE_TOOLCHAIN_FILE=cmake/arm-none-eabi.cmake \
  -DARM_TOOLCHAIN_BIN=/path/to/arm-none-eabi/bin \
  -DFSP_ROOT=/path/to/rz-fsp/rzt
cmake --build build/arm --parallel

cmake -S . -B build/host -DRAM_WRITER_BUILD_FIRMWARE=OFF
cmake --build build/host --parallel
ctest --test-dir build/host --output-on-failure
```

Firmware outputs are `build/arm/ram-writer.{elf,bin,map}`. CMake 3.20+ is
required; omit `ARM_TOOLCHAIN_BIN` when the GNU Arm tools are already on PATH.
The existing `ram-writer/build.sh` wrapper and `ram-writer/test.sh` also work.

OpenOCD must support both `jlink` and `armv8r`; the ordinary upstream 0.12.0
release does not provide `armv8r`. The tested attach setup uses xPack 0.12.0-7.
The Python CLI starts OpenOCD, prepares CPU0, restarts the server without a
board reset, rechecks CPU state and runs the requested operation. It leaves
CPU0 halted and stops the server afterwards. See the guide for board
prerequisites and the optional `--external-openocd` diagnostic mode. The tool
takes over CPU0 and xSPI0;
it cannot resume the interrupted firmware. It writes raw images and does not
generate Renesas ROM boot headers.

## License

Project code is licensed under [MIT](LICENSE). Renesas headers and OpenOCD
are external dependencies and retain their own licenses. See
[third-party notices](THIRD_PARTY_NOTICES.md).

## Faster backups

Rebuild the ARM image after updating; an old `.bin` cannot enable mapped reads.
After the board preparation/probe steps in the guide, start with a small read
and compare it with `--read-mode direct`. Then read a full image:

```sh
python3 ram-writer/flash_writer.py --host 127.0.0.1 \
  --writer build/arm/ram-writer.bin --exclusive-board \
  read --offset 0x60000000 --length 0x04000000 backup.bin
```

The default `--read-mode mapped` configures and validates the xSPI window once,
then reads with CPU0 halted. Output is flushed after each block and progress
shows transferred bytes, rate and ETA. A failure leaves a clearly reported
partial file. There is no automatic fallback to direct mode or unmeasured
speed guarantee. Program/erase still use direct command verification.

## One-command operation

No separate OpenOCD terminal is needed. With CPU1/DMA/watchdogs quiescent and
CPU0 in a privileged EL1 mode with BTCM enabled:

```sh
python3 ram-writer/flash_writer.py \
  --writer build/arm/ram-writer.bin --exclusive-board probe
```

To erase the covering sectors, write a correctly formed boot image and verify:

```sh
python3 ram-writer/flash_writer.py \
  --writer build/arm/ram-writer.bin --exclusive-board \
  program --offset 0x60000000 --erase image.bin
```

`--openocd /path/to/openocd` selects the executable. The default append-only
log is `openocd-rzt2m.log` in the current directory; `--openocd-log` changes it.
An already running local OpenOCD exposing `rzt2m.cpu0` on the selected Tcl
port is identified, halted and shut down before starting the managed server.
Other services/targets are rejected. This automation is covered by real
subprocess/TCP tests and a dummy/noinit xPack check; the automatic sequence
has also passed automatic probe and 256-byte direct read/verify on the board.
Erase/program progress remains covered by the fake-NOR and transport tests. Firmware `.bin` is unchanged
by the lifecycle feature and does not need rebuilding for this Python update.

## Progress and timeout diagnostics

Erase, program, verify and read show a terminal progress bar with byte counts,
rate and ETA (line-based updates when stderr is redirected). Program progress
uses the writer mailbox within each 4 KiB request; completion is reported only
after successful target status. Failed/timed-out mutating requests are never
retried automatically. Error messages name the connection/CPU/operation phase
and the Tcl command that failed. A timed-out RPC stream is closed.

WSL2 can time out connecting to an unused Tcl port. Managed mode first probes
local bind availability and starts its server directly when the port is free;
it also waits for the child to bind before connecting. Existing listeners are
still identified before shutdown. Privileged EL1 exception modes are accepted
for recovery from a crashed application; the actual RAM entry explicitly sets
SVC. User and HYP/EL2 modes remain rejected.

## Buffered programming

The default `program --program-mode buffered` writes through the RZ/T2M xSPI
64-byte memory-write combiner. A 256-byte NOR page uses four program commands,
compared with 32 in the legacy mode. The controller/driver limit for this chip
is 64 bytes; full 256-byte single-command programming is not claimed.
The clock and protocol remain conservative SPI 1S-1S-1S.

Rebuild `build/arm/ram-writer.bin` after updating. The host checks a capability
bit before erasing and rejects an old image with a rebuild instruction.
`program --program-mode direct` selects the original <=8-byte path explicitly.
The CLI prints the mode and maximum command size before starting erase/write.
Bit-transition preflight, WREN/WEL, bounded bridge/WIP waits and direct byte
verification remain mandatory. No uncertain write is retried in another mode.

The fake-NOR suite proves 64 rather than 512 program/WREN cycles for 4 KiB,
including partial/unaligned blocks and >16 MiB addresses. The user completed
buffered programming of 42,060 bytes and subsequent read-only verification
matched the image. With aligned word uploads and combined Tcl polling, this
verification measured 11.3 KiB/s (about 3.6 seconds), versus the earlier reported
0.3 KiB/s. Programming throughput with the new host transport is not yet measured.
Reference: [Renesas QSPI write limits](https://renesas.github.io/rzt-fsp/group___x_s_p_i___q_s_p_i.html).
