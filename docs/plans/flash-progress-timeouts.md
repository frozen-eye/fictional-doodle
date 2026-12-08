# Flash progress and timeout diagnostics

Status: Planned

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
fixtures; run native CTest. Actual cause of the reported port timeout still
requires the user's socket/log evidence.
