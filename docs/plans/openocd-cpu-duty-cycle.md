# Reduce debugger polling stalls

Status: Planned

The reported buffered program and read-only verify both run near 0.3 KiB/s.
Investigate RPC latency and CPU halt duty cycle without interrupting an active
user operation. Combine halt/mailbox-read/conditional-resume in one Tcl RPC;
resume only valid BUSY mailboxes and leave DONE/errors halted. Batch request
publication/resume and use bounded aligned word writes for staging. Preserve
framing, timeout invalidation and no retry of uncertain mutations. Evaluate
Linux TCP quick acknowledgments only with measured evidence and a portable
fallback. Validate semantics on fixtures/dummy OpenOCD, then measure read-only
verify on the board once no other operation is active. No hardware writes are
needed to verify these transport changes.
