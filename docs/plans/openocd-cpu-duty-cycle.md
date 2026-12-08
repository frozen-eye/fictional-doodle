# Reduce debugger polling stalls

Status: Implemented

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

Validation: 71 Python tests and the C model suite pass. Tests cover bounded
word uploads, exact heads/tails, conditional resume, adaptive intervals and
timeout halt. A 4 KiB staging RAM upload measured 13.606 seconds with byte
writes versus 0.163 seconds with word writes, with exact readback. Full
read-only verification of the user-programmed 42,060-byte image matched at
11.3 KiB/s (about 3.6 seconds). No flash writes were performed for transport
validation. Pure Tcl RPC latency measured about 0.57 ms, so TCP quick-ACK
changes were unnecessary and were not added.
