import pathlib
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import flash_writer as fw


class FakeConnection:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.commands = []
        self.writes = []

    def command(self, command):
        self.commands.append(command)
        return ""

    def words(self, address, count):
        assert address == fw.MAILBOX and count == 16
        return next(self.replies)

    def write(self, address, data):
        self.writes.append((address, data))

    def poll_mailbox(self):
        result = next(self.replies)
        running = result[:2] == [fw.MAGIC, 1] and result[3] == fw.BUSY
        self.commands.append("poll_busy" if running else "poll_halted")
        return result


def mailbox(status, detail=0):
    return [fw.MAGIC, 1, 0, status, 0, 0, 0xC2351A, detail] + [0] * 8


class WriterTests(unittest.TestCase):
    def test_address_normalization_and_bounds(self):
        self.assertEqual(fw.flash_range(0x60001000, 4096), 4096)
        self.assertEqual(fw.flash_range(fw.SIZE - 1, 1), fw.SIZE - 1)
        for offset, length in ((-1, 1), (0, 0), (fw.SIZE, 1), (fw.SIZE - 1, 2),
                               (0x64000000, 1), (0, 0x100000000)):
            with self.subTest(offset=offset, length=length):
                with self.assertRaises(fw.WriterError):
                    fw.flash_range(offset, length)

    @patch.object(fw.time, "sleep")
    def test_busy_polls_resume_between_halts(self, unused):
        c = FakeConnection([mailbox(fw.BUSY), mailbox(fw.DONE)])
        writer = fw.Writer(c)
        writer.request(3, 0x1000, 3, b"abc")
        self.assertEqual(c.writes, [(fw.BUFFER, b"abc")])
        self.assertEqual(c.commands, [
            "write_memory 0x10d008 32 {3 1 4096 3}; resume",
            "poll_busy", "poll_halted"])

    @patch.object(fw.time, "sleep")
    def test_failure_leaves_cpu_halted(self, unused):
        c = FakeConnection([mailbox(0x103, 0x2000)])
        with self.assertRaisesRegex(fw.WriterError, "0x103.*0x2000"):
            fw.Writer(c).request(2, 0x2000, 4096)
        self.assertEqual(c.commands[-1], "poll_halted")

    @patch.object(fw.time, "sleep")
    @patch.object(fw.time, "monotonic", side_effect=[0, 31])
    def test_timeout_does_not_resume(self, unused_clock, unused_sleep):
        c = FakeConnection([mailbox(fw.BUSY)])
        with self.assertRaisesRegex(fw.WriterError, "timeout"):
            fw.Writer(c, 30).request(2, 0, 4096)
        self.assertEqual(c.commands[-1], "halt")

    def test_chunking_preserves_partial_tail(self):
        writer = fw.Writer(None)
        calls = []
        writer.request = lambda *args: calls.append(args)
        payload = bytes(i % 256 for i in range(5001))
        writer.transfer(3, 0x60002000, payload)
        self.assertEqual(calls, [(3, 0x2000, 4096, payload[:4096]),
                                 (3, 0x3000, 905, payload[4096:])])

    def test_hyp_and_enabled_caches_rejected_before_download(self):
        for mode, sctlr, error in ((0x1a, 0, "SVC"), (0x13, 4, "SCTLR")):
            c = FakeConnection([])
            def cmd(command):
                c.commands.append(command)
                if command.startswith("dict get"):
                    return str(mode)
                if command == "aarch64 mrc 15 0 1 0 0":
                    return str(sctlr)
                if command == "aarch64 mrc 15 0 9 1 1":
                    return "0x00100003"
                return ""
            c.command = cmd
            with self.subTest(mode=mode, sctlr=sctlr):
                with self.assertRaisesRegex(fw.WriterError, error):
                    fw.Writer(c).start(b"abc")
                self.assertEqual(c.writes, [])

    def test_nonfinite_timeout_rejected_before_connection(self):
        for timeout in ("nan", "inf", "-inf", "0", "-1"):
            with self.subTest(timeout=timeout):
                with patch.object(fw, "TclConnection") as connection:
                    result = fw.main(["--external-openocd", "--writer", "/nonexistent", "--exclusive-board",
                                      "--timeout=" + timeout, "probe"])
                    self.assertEqual(result, 1)
                    connection.assert_not_called()

    def test_interrupt_returns_130_and_halts_cpu(self):
        with patch.object(fw.pathlib.Path, "read_bytes", return_value=b"image"), \
             patch.object(fw, "TclConnection") as connection, \
             patch.object(fw.Writer, "start", side_effect=KeyboardInterrupt):
            result = fw.main(["--external-openocd", "--writer", "writer.bin", "--exclusive-board", "probe"])
            self.assertEqual(result, 130)
            connection.return_value.command.assert_called_with("halt")
            connection.return_value.close.assert_called_once()

    def test_btcm_access_and_base_rejected_before_download(self):
        for btcm in (0x00100000, 0x00200003):
            c = FakeConnection([])
            def cmd(command):
                if command.startswith("dict get"):
                    return "0x13"
                if command == "aarch64 mrc 15 0 1 0 0":
                    return "0"
                if command == "aarch64 mrc 15 0 9 1 1":
                    return str(btcm)
                return ""
            c.command = cmd
            with self.subTest(btcm=btcm):
                with self.assertRaisesRegex(fw.WriterError, "BTCM"):
                    fw.Writer(c).start(b"abc")
                self.assertEqual(c.writes, [])

    @patch.object(fw.time, "sleep")
    def test_startup_waits_for_new_signature_before_init(self, unused):
        c = FakeConnection([[0] * 16, mailbox(0), mailbox(fw.DONE)])
        def cmd(command):
            c.commands.append(command)
            if command.startswith("dict get"):
                return "0x13"
            if command == "aarch64 mrc 15 0 1 0 0":
                return "0"
            if command == "aarch64 mrc 15 0 9 1 1":
                return "0x00100003"
            return ""
        c.command = cmd
        fw.Writer(c).start(b"image")
        self.assertEqual(c.writes, [(fw.IMAGE, b"image"), (fw.MAILBOX, bytes(64))])
        self.assertIn("resume 0x102000", c.commands)
        self.assertEqual(c.commands[-1], "poll_halted")
        self.assertIn("write_memory 0x10d008 32 {1 1 0 0}; resume", c.commands)


class FakeSocket:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.sent = []

    def recv(self, unused):
        return next(self.replies)

    def sendall(self, value):
        self.sent.append(value)


class TransportTests(unittest.TestCase):
    def connection(self, chunks):
        c = object.__new__(fw.TclConnection)
        c.sock = FakeSocket(chunks)
        c.pending = b""
        return c

    def test_fragmented_frame(self):
        c = self.connection([b"OK:0x", b"13\x1a"])
        self.assertEqual(c.command("reg cpsr"), "0x13")
        self.assertTrue(c.sock.sent[0].endswith(b"\x1a"))

    def test_tcl_error_and_closed_connection(self):
        for chunks in ([b"ERR:target not halted\x1a"], [b""]):
            with self.assertRaises(fw.WriterError):
                self.connection(chunks).command("halt")

    def test_empty_tcl_error_identifies_failing_command(self):
        c = self.connection([b"ERR:\x1a"])
        with self.assertRaisesRegex(fw.WriterError, "'halt'.*without Tcl error text"):
            c.command("halt")

    def test_read_requires_requested_byte_count(self):
        c = self.connection([b"OK:1 2\x1a"])
        with self.assertRaisesRegex(fw.WriterError, "short"):
            c.read(fw.BUFFER, 3)


if __name__ == "__main__":
    unittest.main()
