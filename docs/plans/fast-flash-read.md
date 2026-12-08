# Faster flash backups

Status: Planned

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
