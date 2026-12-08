#!/usr/bin/env python3
"""Exclusive-board OpenOCD Tcl transport for the RZ/T2M RAM writer."""
import argparse
import errno
import math
import os
import pathlib
import socket
import secrets
import shutil
import subprocess
import struct
import sys
import time

IMAGE = 0x00102000
MAILBOX = 0x0010D000
BUFFER = 0x0010E000
CHUNK = 4096
READ_BLOCK = 16384
CAP_MAPPED_READ = 1
CAP_BUFFERED_PROGRAM = 2
SIZE = 0x04000000
BASE = 0x60000000
MAGIC = 0x525A4657
BUSY, DONE = 1, 2
PRIVILEGED_EL1_MODES = (0x11, 0x12, 0x13, 0x17, 0x1b, 0x1f)


class WriterError(RuntimeError):
    pass


class CpuNotPreparedError(WriterError):
    pass


def number(value):
    return int(value, 0)


def flash_range(offset, length):
    if BASE <= offset < BASE + SIZE:
        offset -= BASE
    if length <= 0 or offset < 0 or offset >= SIZE or length > SIZE - offset:
        raise WriterError("flash range must be nonempty and inside the 64 MiB IC21")
    return offset


class TclConnection:
    def __init__(self, host, port):
        try:
            self.sock = socket.create_connection((host, port), timeout=5)
        except TimeoutError as exc:
            raise WriterError(f"TCP connect to OpenOCD at {host}:{port} timed out before handshake") from exc
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.pending = b""

    def close(self):
        self.sock.close()

    def command(self, command):
        # Catch OpenOCD Tcl errors explicitly; a raw Tcl port reply has no status.
        try:
            self.sock.sendall(("if {[catch {" + command + "} __fw_result]} {format {ERR:%s} $__fw_result} else {format {OK:%s} $__fw_result}\x1a").encode())
            while b"\x1a" not in self.pending:
                data = self.sock.recv(65536)
                if not data:
                    raise WriterError("OpenOCD closed the Tcl connection")
                self.pending += data
        except (TimeoutError, ConnectionError) as exc:
            # Response framing is uncertain after a timeout. Never reuse this
            # stream or retry a potentially mutating command automatically.
            self.close()
            summary = command.split("{", 1)[0].strip()[:140]
            raise WriterError(f"OpenOCD command {summary!r}: {type(exc).__name__}; "
                              "connection closed; command was not retried") from exc
        reply, self.pending = self.pending.split(b"\x1a", 1)
        reply = reply.decode().strip()
        if not reply.startswith("OK:"):
            detail = reply.removeprefix("ERR:") or "command failed without Tcl error text; inspect OpenOCD log"
            raise WriterError(f"OpenOCD command {command!r}: {detail}")
        return reply[3:]

    def shutdown(self):
        # OpenOCD may close the socket without replying to shutdown.
        self.sock.sendall(b"shutdown\x1a")

    @staticmethod
    def parse_words(result, count):
        try:
            values = [int(x, 0) for x in result.split()]
        except ValueError as exc:
            raise WriterError("invalid OpenOCD memory reply: " + result) from exc
        if any(value < 0 or value > 0xffffffff for value in values):
            raise WriterError("invalid OpenOCD word value")
        if len(values) != count:
            raise WriterError("short OpenOCD memory reply")
        return values

    def words(self, address, count):
        return self.parse_words(self.command(f"read_memory {address:#x} 32 {count}"), count)

    def poll_mailbox(self):
        # Resume valid BUSY work before the reply travels back to Python.
        # Unknown identity, idle, completion and failures remain halted.
        script = (f"halt; set __fw_mailbox [read_memory {MAILBOX:#x} 32 16]; "
                  f"if {{[llength $__fw_mailbox] == 16 && [lindex $__fw_mailbox 0] == {MAGIC} && "
                  "[lindex $__fw_mailbox 1] == 1 && [lindex $__fw_mailbox 3] == 1} {resume}; "
                  "set __fw_mailbox")
        return self.parse_words(self.command(script), 16)

    def write(self, address, data):
        # At most 256 words/request keeps input below the Tcl line limit.
        # Exact byte writes handle only unaligned heads and partial tails.
        position = 0
        while position < len(data):
            current = address+position
            remaining = len(data)-position
            if current % 4 == 0 and remaining >= 4:
                count = min(256, remaining//4)
                values = struct.unpack_from(f"<{count}I", data, position)
                self.command(f"write_memory {current:#x} 32 {{" + " ".join(str(x) for x in values) + "}")
                position += count*4
            else:
                count = min(remaining, 4-current%4)
                self.command(f"write_memory {current:#x} 8 {{" + " ".join(str(x) for x in data[position:position+count]) + "}")
                position += count

    def read(self, address, length):
        """Use aligned 32-bit bursts, with byte reads only at unaligned edges."""
        result = bytearray()
        while len(result) < length:
            current = address + len(result)
            remaining = length - len(result)
            if current % 4 == 0 and remaining >= 4:
                count = min(READ_BLOCK // 4, remaining // 4)
                values = self.words(current, count)
                result.extend(struct.pack(f"<{count}I", *values))
            else:
                count = min(remaining, 4 - current % 4)
                raw = self.command(f"read_memory {current:#x} 8 {count}")
                try:
                    block = bytes(int(x, 0) for x in raw.split())
                except ValueError as exc:
                    raise WriterError("invalid OpenOCD byte reply") from exc
                if len(block) != count:
                    raise WriterError("short OpenOCD byte reply")
                result.extend(block)
        return bytes(result)


class ManagedOpenOCD:
    """Own one local server; never terminate unrelated processes by PID/name."""

    def __init__(self, host, port, executable, config, log, timeout=15):
        if host not in ("localhost", "127.0.0.1", "::1"):
            raise WriterError("managed OpenOCD requires a local host; use --external-openocd for remote servers")
        self.host = "127.0.0.1" if host == "localhost" else host
        self.port = port
        self.executable = shutil.which(os.path.expanduser(executable))
        if self.executable is None:
            raise WriterError(f"OpenOCD executable not found: {executable}; use --openocd /path/to/openocd")
        self.config = pathlib.Path(config).expanduser().resolve()
        if not self.config.is_file():
            raise WriterError(f"OpenOCD configuration not found: {self.config}")
        self.log = pathlib.Path(log).expanduser().absolute()
        self.timeout = timeout
        self.process = None
        self.connection = None
        self.log_stream = None

    @staticmethod
    def identify(connection):
        version = connection.command("version")
        if "Open On-Chip Debugger" not in version:
            raise WriterError("selected port is not an identified OpenOCD server; leaving it untouched")
        connection.command("targets rzt2m.cpu0")

    def _wait_port_closed(self):
        deadline = time.monotonic() + self.timeout
        while not self._port_available():
            if time.monotonic() >= deadline:
                raise WriterError("existing OpenOCD did not shut down; no process was killed")
            time.sleep(0.1)

    def _port_available(self):
        family = socket.AF_INET6 if self.host == "::1" else socket.AF_INET
        try:
            with socket.socket(family) as probe:
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                probe.bind((self.host, self.port))
            return True
        except OSError as exc:
            if exc.errno == errno.EADDRINUSE:
                return False
            raise WriterError(f"cannot check local Tcl port {self.host}:{self.port}: {exc}") from exc

    def _stop_existing(self):
        # WSL2 mirrored networking can time out connecting to an unused port.
        # A local bind proves it is available without a speculative TCP probe.
        if self._port_available():
            return
        print(f"Identifying existing listener at {self.host}:{self.port}...", file=sys.stderr, flush=True)
        try:
            existing = TclConnection(self.host, self.port)
        except ConnectionRefusedError:
            return
        try:
            # Refuse unknown services/targets before sending halt or shutdown.
            self.identify(existing)
            print("Stopping existing local OpenOCD for rzt2m.cpu0...", file=sys.stderr, flush=True)
            existing.command("halt")
            existing.shutdown()
        finally:
            existing.close()
        self._wait_port_closed()

    def open(self):
        # Check log accessibility before stopping an existing debug session.
        with self.log.open("a", encoding="utf-8"):
            pass
        self._stop_existing()
        return self.start()

    def start(self):
        if self.process is not None:
            raise WriterError("managed OpenOCD is already started")
        token = secrets.token_hex(16)
        command = [self.executable, "-c", f"bindto {self.host}",
                   "-c", f"tcl_port {self.port}", "-c", "gdb_port disabled",
                   "-c", "telnet_port disabled", "-s", str(self.config.parent),
                   "-f", str(self.config), "-c", f"set __ram_writer_session {token}"]
        print(f"Starting OpenOCD; log: {self.log}", file=sys.stderr, flush=True)
        self.log_stream = self.log.open("a", encoding="utf-8")
        self.log_stream.write("\nStarting managed OpenOCD\n")
        self.log_stream.flush()
        try:
            self.process = subprocess.Popen(command, stdin=subprocess.DEVNULL,
                                            stdout=self.log_stream, stderr=subprocess.STDOUT,
                                            start_new_session=(os.name != "nt"))
            deadline = time.monotonic() + self.timeout
            last_error = None
            while True:
                code = self.process.poll()
                if code is not None:
                    raise WriterError(f"OpenOCD exited with status {code}; inspect {self.log}")
                connection = None
                if not self._port_available():
                    try:
                        connection = TclConnection(self.host, self.port)
                    except ConnectionRefusedError:
                        pass
                if connection is not None:
                    try:
                        if connection.command("set __ram_writer_session") != token:
                            raise WriterError("Tcl port belongs to another server; managed startup refused")
                        self.identify(connection)
                        try:
                            connection.command("halt")
                        except (OSError, WriterError) as exc:
                            # The listener can open before target examination.
                            # Retry only after the session marker matched.
                            last_error = str(exc)
                            connection.close()
                        else:
                            self.connection = connection
                            return connection
                    except BaseException:
                        connection.close()
                        raise
                if time.monotonic() >= deadline:
                    raise WriterError(f"OpenOCD startup timeout; last target error: {last_error}; inspect {self.log}")
                time.sleep(0.1)
        except BaseException:
            self.stop()
            raise

    def restart(self):
        print("Restarting OpenOCD to refresh CPU0 state (no board reset)...",
              file=sys.stderr, flush=True)
        self.stop()
        return self.start()

    def stop(self):
        connection, self.connection = self.connection, None
        try:
            if connection is not None:
                try:
                    connection.command("halt")
                except (OSError, WriterError):
                    pass
                try:
                    connection.shutdown()
                except OSError:
                    pass
                finally:
                    connection.close()
            if self.process is not None:
                try:
                    self.process.wait(timeout=self.timeout)
                except subprocess.TimeoutExpired:
                    # Only the child created by this invocation is eligible.
                    self.process.terminate()
                    try:
                        self.process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        self.process.kill()
                        self.process.wait(timeout=3)
        finally:
            self.process = None
            if self.log_stream is not None:
                self.log_stream.close()
                self.log_stream = None


def prepared_writer(server, timeout):
    connection = server.open()
    for attempt in range(2):
        print("Preparing CPU0 MPU and caches...", file=sys.stderr, flush=True)
        actual = Writer(connection, timeout).prepare_cpu()
        print(f"Prepared CPU0 SCTLR={actual:#010x}", file=sys.stderr, flush=True)
        connection = server.restart()
        writer = Writer(connection, timeout)
        try:
            writer.check_cpu()
        except CpuNotPreparedError:
            if attempt:
                raise
            print("CPU state was restored during shutdown; repeating preparation once...",
                  file=sys.stderr, flush=True)
        else:
            return writer
    raise WriterError("CPU preparation did not persist across OpenOCD restart")


class OperationProgress:
    def __init__(self, total, label):
        self.total = total
        self.label = label
        self.started = time.monotonic()
        self.last = -math.inf
        self.completed = 0

    def update(self, completed):
        self.completed = max(self.completed, min(completed, self.total))
        now = time.monotonic()
        if now - self.last < 1 and self.completed != self.total:
            return
        self.last = now
        elapsed = max(now - self.started, 1e-9)
        rate = self.completed / elapsed
        eta = f"{(self.total-self.completed)/rate:.0f}s" if rate else "--"
        percent = self.completed/self.total*100
        if self.completed < self.total:
            percent = min(percent, 99.9)
        filled = int(self.completed/self.total*24)
        bar = "#"*filled + "-"*(24-filled)
        text = (f"{self.label} [{bar}] {percent:5.1f}% {self.completed}/{self.total} bytes, "
                f"{rate/1024:.1f} KiB/s, ETA {eta}")
        interactive = sys.stderr.isatty()
        print(("\r" if interactive else "")+text,
              end="\n" if not interactive or self.completed == self.total else "",
              file=sys.stderr, flush=True)


class ReadProgress(OperationProgress):
    def __init__(self, total):
        super().__init__(total, "Read")


def cache_operands(level, ccsidr):
    """Decode the legacy CCSIDR set/way format implemented by Cortex-R52."""
    line_shift = (ccsidr & 7) + 4
    ways = ((ccsidr >> 3) & 0x3ff) + 1
    sets = ((ccsidr >> 13) & 0x7fff) + 1
    if not 0 <= level < 7 or ways > 16 or sets > 8192 or ways * sets > 65536:
        raise WriterError("unsupported cache geometry; CPU preparation refused")
    way_shift = 32 - (ways - 1).bit_length()
    if ways > 1 and (sets - 1) << line_shift >= 1 << way_shift:
        raise WriterError("overlapping cache set/way fields; CPU preparation refused")
    return [((way << way_shift) if ways > 1 else 0) | (index << line_shift) | (level << 1)
            for way in reversed(range(ways)) for index in reversed(range(sets))]


class Writer:
    def __init__(self, connection, timeout=30):
        self.connection = connection
        self.timeout = timeout
        self.capabilities = 0

    def prepare_cpu(self):
        """CP15-only takeover. Restart OpenOCD before any RAM transfer/resume."""
        c = self.connection
        c.command("targets rzt2m.cpu0")
        c.command("halt")
        cpsr = int(c.command("dict get [get_reg cpsr] cpsr"), 0)
        if cpsr & 0x1f not in PRIVILEGED_EL1_MODES:
            raise WriterError("CPU preparation requires privileged EL1 (SVC/System/IRQ/FIQ/Abort/Undefined); User/HYP unsupported")
        midr = int(c.command("aarch64 mrc 15 0 0 0 0"), 0)
        if midr & 0xff0ffff0 != 0x410fd130:
            raise WriterError(f"CPU preparation supports Cortex-R52 only; MIDR={midr:#010x}")
        sctlr = int(c.command("aarch64 mrc 15 0 1 0 0"), 0)
        clidr = int(c.command("aarch64 mrc 15 1 0 0 1"), 0)
        selector = int(c.command("aarch64 mrc 15 2 0 0 0"), 0)
        operands = []
        try:
            for level in range(7):
                kind = (clidr >> (3 * level)) & 7
                if kind > 4:
                    raise WriterError("reserved CLIDR cache type; CPU preparation refused")
                if kind in (2, 3, 4):
                    c.command(f"aarch64 mcr 15 2 0 0 0 {level << 1}")
                    c.command("aarch64 mcr 15 0 7 5 4 0")  # CP15 ISB
                    ccsidr = int(c.command("aarch64 mrc 15 1 0 0 0"), 0)
                    operands.extend(cache_operands(level, ccsidr))
                    if len(operands) > 65536:
                        raise WriterError("cache hierarchy exceeds maintenance budget")
        finally:
            c.command(f"aarch64 mcr 15 2 0 0 0 {selector}")
            c.command("aarch64 mcr 15 0 7 5 4 0")
        # No read_memory/write_memory or resume is permitted below: OpenOCD
        # retains the old SCTLR snapshot until a fresh debug-entry/server.
        c.command(f"reg cpsr {cpsr | 0x1c0:#x}")
        c.command("aarch64 mcr 15 0 7 10 4 0")  # drain buffered stores: DSB
        for operand in operands:
            c.command(f"aarch64 mcr 15 0 7 14 2 {operand}")  # DCCISW
        c.command("aarch64 mcr 15 0 7 10 4 0")
        desired = sctlr & ~0x1005
        c.command(f"aarch64 mcr 15 0 1 0 0 {desired}")
        c.command("aarch64 mcr 15 0 7 5 4 0")
        c.command("aarch64 mcr 15 0 7 5 0 0")  # ICIALLU
        c.command("aarch64 mcr 15 0 7 5 6 0")  # BPIALL
        c.command("aarch64 mcr 15 0 7 10 4 0")
        c.command("aarch64 mcr 15 0 7 5 4 0")
        actual = int(c.command("aarch64 mrc 15 0 1 0 0"), 0)
        if actual != desired:
            raise WriterError(f"CPU preparation SCTLR readback {actual:#010x}, expected {desired:#010x}")
        return actual

    def check_cpu(self):
        c = self.connection
        c.command("targets rzt2m.cpu0")
        c.command("halt")
        cpsr = int(c.command("dict get [get_reg cpsr] cpsr"), 0)
        if cpsr & 0x1f not in PRIVILEGED_EL1_MODES:
            raise WriterError("CPU0 requires privileged EL1 (SVC/System/IRQ/FIQ/Abort/Undefined); no User/EL2/Hyp transition is implemented")
        sctlr = int(c.command("aarch64 mrc 15 0 1 0 0"), 0)
        if sctlr & ((1 << 0) | (1 << 2) | (1 << 12)):
            raise CpuNotPreparedError(f"CPU0 SCTLR={sctlr:#010x}: M/C/I must be clear before download; disable MPU/caches using a verified board setup")
        # FSP startup_core.c configures IMP_BTCMREGIONR with c9,c1,1,
        # base 0x00100000 and both EL access-enable bits set.
        btcm = int(c.command("aarch64 mrc 15 0 9 1 1"), 0)
        if btcm & 0xffffe000 != 0x00100000 or btcm & 3 != 3:
            raise WriterError("CPU0 BTCM must be at 0x00100000 with EL access enabled")
        return sctlr

    def start(self, image):
        self.check_cpu()
        c = self.connection
        if not image or len(image) > 0x0010C000 - IMAGE:
            raise WriterError("writer binary is empty or overlaps the reserved stack")
        c.write(IMAGE, image)
        # Erase an earlier session's signature before executing startup.
        c.write(MAILBOX, bytes(64))
        c.command("reg cpsr 0xd3")
        c.command(f"resume {IMAGE:#x}")
        deadline = time.monotonic() + self.timeout
        while True:
            time.sleep(0.01)
            c.command("halt")
            words = c.words(MAILBOX, 16)
            if words[:2] == [MAGIC, 1] and words[3] == 0:
                break
            if time.monotonic() >= deadline:
                raise WriterError("RAM writer startup timeout; CPU0 left halted")
            c.command("resume")
        self.capabilities = words[9]
        self.request(1, 0, 0)

    def request(self, command, offset, length, data=None, progress=None):
        c = self.connection
        if data is not None:
            if len(data) != length or length > CHUNK:
                raise WriterError("invalid staging buffer length")
            c.write(BUFFER, data)
        publication = []
        if progress:
            publication.append(f"write_memory {MAILBOX+32:#x} 32 {{0}}")
        words = [command, BUSY, offset, length]
        publication.append(f"write_memory {MAILBOX+8:#x} 32 {{" + " ".join(str(v) for v in words) + "}")
        publication.append("resume")
        c.command("; ".join(publication))
        deadline = time.monotonic()+self.timeout
        interval = 0.05
        while True:
            time.sleep(interval)
            result = c.poll_mailbox()
            if result[:2] != [MAGIC, 1]:
                raise WriterError("RAM writer mailbox identity changed")
            status = result[3]
            if status == DONE:
                if progress:
                    progress(length)
                return result
            if status != BUSY:
                raise WriterError(f"RAM writer status {status:#x}, detail {result[7]:#x}, JEDEC {result[6]:06x}")
            if progress:
                progress(min(result[8], max(0, length-1)))
            if time.monotonic() >= deadline:
                # A valid BUSY poll already resumed the CPU; stop it on timeout.
                c.command("halt")
                raise WriterError(f"RAM writer command {command} timeout at offset {offset:#x}; CPU0 left halted")
            interval = min(interval*2, 0.25)

    def read_blocks(self, offset, length, mode="mapped"):
        offset = flash_range(offset, length)
        if mode not in ("mapped", "direct"):
            raise WriterError("unknown read mode")
        if mode == "mapped":
            if not self.capabilities & CAP_MAPPED_READ:
                raise WriterError("writer image lacks mapped-read support; rebuild ram-writer.bin "
                                  "or select read --read-mode direct")
            result = self.request(6, offset, length)
            if result[10] != BASE:
                raise WriterError("invalid mapped-read base returned by RAM writer")
        # Setup runs before opening/truncating the output. Mapping is enabled
        # and validated once; CPU0 stays halted for every subsequent block.
        def blocks():
            step = READ_BLOCK if mode == "mapped" else CHUNK
            for position in range(0, length, step):
                count = min(step, length-position)
                if mode == "direct":
                    self.request(5, offset+position, count)
                address = BASE+offset+position if mode == "mapped" else BUFFER
                block = self.connection.read(address, count)
                if len(block) != count:
                    raise WriterError("short flash read block")
                yield block
        return blocks()

    def read_to_file(self, path, offset, length, mode="mapped", progress=None):
        blocks = self.read_blocks(offset, length, mode)
        completed = 0
        opened = False
        try:
            with pathlib.Path(path).open("wb") as destination:
                opened = True
                if progress:
                    progress(0)
                for block in blocks:
                    if not block or len(block) > length-completed:
                        raise WriterError("invalid flash read block length")
                    if destination.write(block) != len(block):
                        raise WriterError("short output file write")
                    destination.flush()
                    completed += len(block)
                    if progress:
                        progress(completed)
                if completed != length:
                    raise WriterError("incomplete flash read")
        except (OSError, WriterError, KeyboardInterrupt):
            if opened:
                print(f"INCOMPLETE: {path} contains {completed}/{length} completed bytes; "
                      "do not use it as a complete backup.", file=sys.stderr, flush=True)
            raise
        return completed

    def program_command(self, mode):
        if mode == "direct":
            return 3
        if mode != "buffered":
            raise WriterError("unknown program mode")
        if not self.capabilities & CAP_BUFFERED_PROGRAM:
            raise WriterError("writer image lacks 64-byte buffered programming; rebuild ram-writer.bin "
                              "or select program --program-mode direct. No erase was started.")
        return 7

    def erase(self, offset, length, progress=None):
        offset = flash_range(offset, length)
        if (offset | length) & (CHUNK-1):
            raise WriterError("erase offset and length must be 4 KiB aligned")
        if progress:
            progress(0)
        for position in range(0, length, CHUNK):
            self.request(2, offset+position, CHUNK,
                         progress=(lambda done, base=position: progress(base+done)) if progress else None)

    def transfer(self, operation, offset, data=None, length=None, progress=None):
        length = len(data) if data is not None else length
        offset = flash_range(offset, length)
        result = bytearray()
        if progress:
            progress(0)
        for pos in range(0, length, CHUNK):
            count = min(CHUNK, length - pos)
            block = None if data is None else data[pos:pos + count]
            if progress:
                self.request(operation, offset+pos, count, block,
                             progress=lambda done, base=pos: progress(base+done))
            else:
                self.request(operation, offset+pos, count, block)
            if operation == 5:
                result.extend(self.connection.read(BUFFER, count))
        return bytes(result)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=6666)
    parser.add_argument("--external-openocd", action="store_true",
                        help="connect to an existing server without starting, preparing or stopping it")
    parser.add_argument("--openocd", default="openocd", help="OpenOCD executable for managed mode")
    parser.add_argument("--openocd-config", type=pathlib.Path,
                        default=pathlib.Path(__file__).resolve().parent / "openocd/rsk-rzt2m-jlink-ob.cfg",
                        help="attach-only board configuration for managed mode")
    parser.add_argument("--openocd-log", type=pathlib.Path, default=pathlib.Path("openocd-rzt2m.log"))
    parser.add_argument("--server-timeout", type=float, default=15, help="managed server startup/shutdown timeout")
    parser.add_argument("--writer", type=pathlib.Path, help="RAM writer .bin (not an application image)")
    parser.add_argument("--timeout", type=float, default=30, help="per-request timeout in seconds")
    parser.add_argument("--exclusive-board", action="store_true", required=True,
                        help="confirm CPU1/DMA are quiescent and CPU0 TCM is enabled; interrupted firmware will be replaced")
    subs = parser.add_subparsers(dest="operation", required=True)
    subs.add_parser("probe")
    subs.add_parser("prepare-cpu", help="prepare CPU0 and restart managed OpenOCD (external mode requires manual restart)")
    for name in ("erase", "read", "program", "verify"):
        sub = subs.add_parser(name)
        sub.add_argument("--offset", type=number, required=True, help="flash offset or mapped address")
        if name in ("erase", "read"):
            sub.add_argument("--length", type=number, required=True)
        if name in ("read", "program", "verify"):
            sub.add_argument("file", type=pathlib.Path)
        if name == "read":
            sub.add_argument("--read-mode", choices=("mapped", "direct"), default="mapped",
                             help="mapped: bulk read with CPU0 halted (default); direct: conservative SPI commands")
        if name == "program":
            sub.add_argument("--program-mode", choices=("buffered", "direct"), default="buffered",
                             help="buffered: <=64-byte bridge writes (default); direct: legacy <=8-byte writes")
            sub.add_argument("--erase", action="store_true", help="erase covering sectors first; offset must be 4 KiB aligned, final sector tail is erased")
    args = parser.parse_args(argv)
    c = None
    server = None
    phase = "input validation"
    try:
        if not math.isfinite(args.timeout) or args.timeout <= 0:
            raise WriterError("timeout must be finite and positive")
        if not math.isfinite(args.server_timeout) or args.server_timeout <= 0:
            raise WriterError("server timeout must be finite and positive")
        if not 1 <= args.port <= 65535:
            raise WriterError("Tcl port must be between 1 and 65535")
        if args.operation != "prepare-cpu" and args.writer is None:
            raise WriterError("--writer is required for this operation")
        image = args.writer.read_bytes() if args.operation != "prepare-cpu" else None
        if image is not None and (not image or len(image) > 0x0010C000 - IMAGE):
            raise WriterError("writer binary is empty or overlaps the reserved stack")
        payload = args.file.read_bytes() if args.operation in ("program", "verify") else None
        if args.operation not in ("probe", "prepare-cpu"):
            length = len(payload) if payload is not None else args.length
            offset = flash_range(args.offset, length)
            if args.operation == "erase" and (offset % CHUNK or length % CHUNK):
                raise WriterError("erase offset and length must be 4 KiB aligned")
            if args.operation == "program" and args.erase and offset % CHUNK:
                raise WriterError("program --erase requires a 4 KiB aligned offset")
        phase = "OpenOCD connection and CPU preparation"
        if args.external_openocd:
            c = TclConnection(args.host, args.port)
            writer = Writer(c, args.timeout)
            if args.operation == "prepare-cpu":
                actual = writer.prepare_cpu()
                print(f"CPU0 SCTLR={actual:#010x}; MPU and caches disabled. CPU remains halted.")
                print("Restart external OpenOCD now; then run the operation. Do not resume firmware.")
                return 0
        else:
            protected_paths = [args.writer, args.openocd_config]
            if args.operation in ("program", "verify", "read"):
                protected_paths.append(args.file)
            if any(path is not None and pathlib.Path(path).expanduser().resolve() == args.openocd_log.expanduser().resolve()
                   for path in protected_paths):
                raise WriterError("OpenOCD log must differ from firmware/configuration/input/output files")
            server = ManagedOpenOCD(args.host, args.port, args.openocd,
                                    args.openocd_config, args.openocd_log, args.server_timeout)
            writer = prepared_writer(server, args.timeout)
            if args.operation == "prepare-cpu":
                print("CPU0 prepared and OpenOCD restarted; CPU0 remains halted.")
                return 0
        phase = "RAM writer download and initialization"
        print("Loading RAM writer...", file=sys.stderr, flush=True)
        writer.start(image)
        phase = args.operation
        if args.operation == "probe":
            words = writer.connection.words(MAILBOX, 16)
            print(f"IC21 JEDEC {words[6]:06x}, 64 MiB")
        elif args.operation == "erase":
            phase = "erase"
            writer.erase(offset, length, OperationProgress(length, "Erase").update)
        elif args.operation == "read":
            phase = "read"
            progress = ReadProgress(length)
            writer.read_to_file(args.file, offset, length, args.read_mode, progress.update)
        else:
            if args.operation == "program":
                phase = "program setup"
                program_command = writer.program_command(args.program_mode)
                maximum = 64 if program_command == 7 else 8
                print(f"Program mode: {args.program_mode}, SPI 1S-1S-1S, up to {maximum} bytes/command",
                      file=sys.stderr, flush=True)
                if args.erase:
                    phase = "erase"
                    erase_length = (length+CHUNK-1)//CHUNK*CHUNK
                    writer.erase(offset, erase_length, OperationProgress(erase_length, "Erase").update)
                phase = "program"
                writer.transfer(program_command, offset, payload, progress=OperationProgress(length, "Program").update)
            phase = "verify"
            writer.transfer(4, offset, payload, progress=OperationProgress(length, "Verify").update)
        print("OK; CPU0 halted. Power-cycle before normal boot.")
        return 0
    except KeyboardInterrupt:
        print("Interrupted; attempting to halt CPU0.", file=sys.stderr)
        return 130
    except (OSError, ValueError, WriterError) as exc:
        print(f"ERROR [{phase}]: {exc}", file=sys.stderr)
        if server is not None:
            print(f"OpenOCD log: {server.log}", file=sys.stderr)
        return 1
    finally:
        if server is not None:
            server.stop()
        if c is not None:
            try:
                c.command("halt")
            except (OSError, WriterError):
                pass
            c.close()


if __name__ == "__main__":
    raise SystemExit(main())
