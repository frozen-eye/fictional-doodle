# Page-sized NOR programming

Status: Implemented

## Goal
Replace <=8-byte manual program cycles with controller-backed buffered writes
of up to 64 bytes without crossing buffer or NOR-page boundaries. Retain the conservative
single-lane clock/protocol, JEDEC/SFDP gating, bit-transition preflight, WEL/WIP
checks and independent direct-read verification. Keep a direct fallback mode
for diagnostics; do not retry an uncertain mutating operation automatically.

## Design and verification
Investigate the xSPI memory-write bridge, write combination/flush semantics,
and controller completion/error registers before enabling page programming.
Implement a bounded board page API, page splitting in the writer, capability
advertisement and a clear host indication of mode. Cross-build and extend
fake-NOR/bridge tests for alignment, page tails, >16 MiB addresses, busy/error
handling, ignored/protected writes, exact cycle counts and verification.
Hardware checks must back up and restore any modified data; do not select an
arbitrary flash sector or overwrite unrelated content for a benchmark. Report
whether a full single-command page was actually demonstrated on hardware.


## Implementation and correction
Official Renesas RZT FSP documentation and its BSD-3-Clause r_xspi_qspi.c
establish the RZ/T2M limit of 64 bytes. The earlier full-256-byte command
proposal was incorrect; a page now uses four operations, not one. No GPL
source was copied. The standalone backend uses the documented combiner
settings and partial-buffer push sequence with bounded bridge-idle waits.
The routine does not require catching a transient busy pulse that debugger
halts could miss, and closes mapped writes on return. Writer command 7
preserves request preflight, WEL/WIP checks, error invalidation and direct
verification. Capabilities and --program-mode buffered/direct select the path;
old images are rejected before erase in buffered mode. Firmware ABI addresses
are unchanged; a new ARM binary is required.

## Verification and hardware limit
GNU Arm 13.3.1 CMake build passed: text 4844 bytes, BSS/reservations 4164,
inside the original BTCM layout. Native CTest passed 66 Python tests plus the
C fake-NOR suite. Expanded C tests compare 512 direct versus 64 buffered
program/WREN cycles for 4 KiB, both addressing profiles, 64/256-byte boundaries,
unaligned tails, last address, invalid lengths, needs-erase preflight, ignored
programs, stuck WEL, bridge errors and WIP timeouts. ASan/UBSan also passed
with leak detection disabled for the environment's ptrace restrictions.

Hardware backup of the first 4 KiB succeeded using direct read and the new
image's non-mutating path. A test to reprogram the identical first 256 bytes
without erase was prepared but not executed pending explicit consent for that
hardware payload/target. The dump remains only under /tmp, not in Git.
No actual buffered program or throughput measurement has been demonstrated.
Software implementation is complete; hardware acceptance remains outstanding.

References: https://renesas.github.io/rzt-fsp/group___x_s_p_i___q_s_p_i.html
and https://github.com/renesas/rz-fsp/blob/master/rzt/rz/fsp/src/r_xspi_qspi/r_xspi_qspi.c
