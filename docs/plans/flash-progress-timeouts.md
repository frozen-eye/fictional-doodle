# Flash progress and timeout diagnostics

Status: Implemented

Add bounded, contextual TCP connect/command timeout errors, invalidate a socket
after an uncertain timed-out request (never retry erase/program), and identify
the managed startup/operation phase in CLI errors. Announce existing-server
identification before its first RPC. Preserve server ownership rules: an
unresponsive unidentified listener must not be killed automatically.

Add a terminal progress bar for erase, program and verify, with byte counts,
rate/ETA and within-request mailbox progress. Only report completed work after
successful target status; do not show completion on failures. Keep piped logs
readable and preserve existing CLI behavior and firmware ABI. Verify transport
failures, progress callbacks, phase attribution and cleanup using mock/TCP
fixtures; run native CTest. The port timeout was reproduced on the actual PX13 WSL2 host; details follow.


## Result and verification
On PX13 (6.18.58.1-microsoft-standard-WSL2), TCP connect to 127.0.0.1:6666
with no Linux listener timed out after one second while local bind succeeded.
Managed lifecycle now uses bind availability for initial port discovery,
shutdown completion and child startup readiness before connecting. Occupied
ports still require server/target identification; ownership safeguards remain.
TCP/RPC errors include endpoint/command and operation phase. A timed-out
stream is closed without retrying its potentially mutating command.

OperationProgress displays erase/program/verify/read bars, bytes, rate and
ETA with TTY cursor updates or periodic log lines. Request progress clears
stale mailbox progress, aggregates per-chunk updates and never reports 100%
before DONE. Erase totals account for rounded sectors. No firmware ABI or
ARM binary change is required.

Actual hardware preflight found CPU0 in Undefined Instruction at 0x00106004,
CPSR 0x200001db. Recovery now accepts privileged EL1 exception/System modes
while retaining R52 identity, SCTLR and BTCM guards; the existing explicit
SVC CPSR write precedes RAM entry. User/HYP/EL2 remain rejected. Automatic
prepare/restart/probe then succeeded (JEDEC C2351A), followed by direct read
and verify of 256 bytes using the progress display. The client left CPU0
halted. No flash erase or program was executed, and the sample is kept only
under /tmp, outside the repository. Actual hardware erase/program progress
still requires a future authorized programming run.

All 64 Python tests plus the C fake-NOR suite passed via native CTest. New
regressions cover free-port discovery without speculative connect, timeout
context/socket invalidation/no retry, mailbox progress reset, chunk aggregation,
no false completion, 99.9% pending display and exception-mode preflight.
`git diff --check` passes. README documents the WSL issue, progress and recovery.
