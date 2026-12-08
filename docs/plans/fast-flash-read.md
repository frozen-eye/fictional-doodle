# Faster flash backups

Status: Implemented

## Goal
Remove repeated 8-byte SPI command and CPU halt/resume overhead from bulk
backups. Stream each completed block to the destination with progress/rate
reporting. Keep direct SPI reads available for comparison and keep all flash
mutations on the existing verified-by-direct-read path.

## Design
Add a read-only xSPI0 memory-map setup command using the SFDP-selected read
opcode and four-byte addressing. Validate selected mapped samples against
direct SPI reads before allowing the host to read mapped addresses while CPU0
remains halted. Clear controller read buffers and disable prefetch, retain the
existing slow SPI clock and single-lane protocol. Read aligned 32-bit OpenOCD
blocks instead of byte-sized Tcl requests, handle arbitrary leading/trailing
bytes, and allow explicit direct mode for diagnostics. Keep the 4 KiB mailbox
buffer and existing command numbers compatible; use capability discovery for
new firmware and fail clearly with old images.

## Verification
Cross-build; fake NOR tests for map readiness, sample mismatch and bounds;
transport tests for word batching, byte order, tails and malformed replies;
CLI tests for incremental file writes, partial failures and progress. Compare
counts of target commands for a fixed synthetic transfer. Hardware acceptance
requires direct-vs-mapped comparisons at the boot header, around 16 MiB, and at
the end of flash, followed by a full backup with measured throughput. Do not
claim a speed multiplier before board measurements.

## Risks
Controller map/address formatting and CPU debug access remain unverified on
hardware. CPU caches/MPU and external master prerequisites remain mandatory.
No automatic fallback after an uncertain mapped transfer, no higher SPI/debug
clock, and no quad-enable writes. A partially read output is intentionally
retained and must be reported as incomplete on error.


## Implemented
- `board.c`: read-only CS0 memory-map setup using the discovered 03h/13h
  command, four address bytes, existing /64 SPI clock, disabled prefetch/XIP
  and cleared controller buffer. No nonvolatile flash configuration changes.
- `writer.c`: command 6 validates mapped/direct samples at requested edges,
  zero, the 16 MiB boundary and flash end. Capability bit at mailbox index 9
  prevents using the mode with an old image; index 10 returns the mapped base
  only on success. ABI addresses and erase/program behavior remain unchanged.
- `flash_writer.py`: default mapped reads with CPU0 halted after one setup;
  16 KiB aligned 32-bit memory RPCs with byte-exact edges; explicit direct
  mode, per-block file flush, bounded memory and progress/rate/ETA reporting.
  Failed/interrupted transfers retain reported incomplete output. Unsupported
  firmware and map errors are detected before truncating an existing output.

## Verification and limits
GNU Arm 13.3.1 cross-build passed (4320 text bytes, 4164 BSS/reservations), with
entry 0x00102000 and mailbox/buffer still inside the original BTCM layout.
All 39 Python tests and the C fake-NOR suite passed through CTest. New tests
cover exact word byte order, unaligned/tail ranges, >16 MiB addresses, one map
setup without per-block resume, capability and map failures, incremental file
visibility, partial files and interrupts. C model adds both addressing profiles,
map mismatch/setup errors and no-mutation assertions; ASan/UBSan also passed
with leak detection disabled for the environment's ptrace restrictions.
A deterministic 16 KiB transport test now needs one memory RPC versus the
previous 64. No hardware throughput or speed multiplier has been measured.
The map backend and large debug reads still require hardware acceptance;
README prescribes direct-vs-mapped comparisons before trusting full backups.
Only software-issued manual SPI commands were eliminated from the bulk path;
the xSPI controller still performs underlying serial memory transactions.
