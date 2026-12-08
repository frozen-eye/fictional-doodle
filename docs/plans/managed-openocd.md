# Managed OpenOCD lifecycle

Status: Implemented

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


## Result
`ManagedOpenOCD` in flash_writer.py launches OpenOCD from PATH or --openocd,
using an attach-only board file resolved relative to the script. It binds a
local Tcl endpoint, disables unused GDB/Telnet listeners, appends phase output
to the selected log, validates an invocation marker/version/target and waits
until halt succeeds. An existing listener is halted/shut down only after
OpenOCD/target identification. The managed child is stopped via Tcl shutdown,
with bounded terminate/kill fallback restricted to that Popen child.

`prepared_writer` performs the already implemented CP15-only sequence,
restarts the server without a reset, and checks CPU state on the fresh
connection before download. Unexpected SCTLR restoration permits one retry;
all other failures stop before RAM/flash access. Input/range/log-path checks
precede server takeover. --external-openocd preserves the previous manual
lifecycle for remote/custom setups. No ARM firmware changes are needed.

## Verification
All 56 Python tests plus the C NOR model passed through native CTest. New
coverage includes real subprocess/TCP framing, start/preparation/restart/probe,
erase/program/verify ordering, existing recognized server replacement,
unknown service and wrong-target preservation, foreign marker rejection,
listener-before-examination readiness, startup exit/timeout cleanup, persistent
SCTLR restoration, preparation failure, Ctrl-C policy and empty image rejection.
Fixture paths include spaces. Tests use fake state/mailboxes, not real flash.
Loopback tests required sandbox network elevation in this environment.

An actual xPack OpenOCD 0.12.0-7 process passed Tcl identification/session marker,
restart and shutdown with dummy/noinit and Tcl target/halt stubs; no USB or
board was accessed. The bundled board configuration and managed command-line
flags also parse offline before init. Full automatic board operation remains
unverified; manual preparation and subsequent probe were validated earlier by
the user. Custom configs must not reset or resume the board on startup. The
script cannot establish CPU1/DMA/watchdog quiescence. It leaves CPU0 halted
where communication permits, and does not cancel an already active NOR write.
`git diff --check` passes. Updated README describes the one-command workflow,
external mode, logs, lifecycle ownership and hardware limits.
