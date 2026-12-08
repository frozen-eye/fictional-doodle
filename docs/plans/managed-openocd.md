# Managed OpenOCD lifecycle

Status: Planned

## Goal
Run board operations with one Python invocation: start OpenOCD, prepare CPU0,
restart the server without a board reset, recheck CPU state, run the operation,
then leave CPU0 halted and stop the managed server. Retain an explicit external
server mode for remote/custom setups and manual diagnostics.

## Design
Default to a locally managed subprocess with the bundled attach-only board
configuration. Validate inputs/executable/config before board takeover. An
existing server at the selected local Tcl port may be shut down only after
identifying OpenOCD and selecting rzt2m.cpu0. Never use global process killing.
Use argument arrays, a session marker, append-only log output, bounded startup/
shutdown, and cleanup restricted to the process started by this invocation.
Run CP15-only preparation before the mandatory restart, then retain all SVC,
SCTLR and BTCM guards before RAM/flash access. Retry preparation at most once
if SCTLR is unexpectedly restored after restart. Fail before download on all
other state/setup errors. Managed mode is local-only; external mode preserves
manual lifecycle control.

## Verification
Unit-test process ownership, readiness, restart order, startup/prepare failures,
timeouts, occupied ports and Ctrl-C cleanup. Use a lightweight fake Tcl server
subprocess to exercise real process/socket lifecycle without USB or hardware.
Run the existing native CTest suite. Documentation must distinguish previously
validated manual preparation from the new unverified-on-hardware automation.
