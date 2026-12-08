# Page-sized NOR programming

Status: Planned

## Goal
Replace <=8-byte manual program cycles with a controller-backed page write of
up to 256 bytes without crossing a page boundary. Retain the conservative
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
