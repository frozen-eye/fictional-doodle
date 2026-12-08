import contextlib
import io
import pathlib
import socket
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import flash_writer as fw
from test_flash_writer import FakeConnection, mailbox


class TimeoutTests(unittest.TestCase):
    def test_command_timeout_closes_stream_without_retry(self):
        c = object.__new__(fw.TclConnection)
        c.sock = Mock()
        c.sock.recv.side_effect = TimeoutError("timed out")
        c.pending = b""
        with self.assertRaisesRegex(fw.WriterError, "'version'.*TimeoutError.*not retried"):
            c.command("version")
        c.sock.close.assert_called_once()
        c.sock.sendall.assert_called_once()

    def test_connect_timeout_has_endpoint_context(self):
        with patch.object(fw.socket, "create_connection", side_effect=TimeoutError):
            with self.assertRaisesRegex(fw.WriterError, "127.0.0.1:6666.*before handshake"):
                fw.TclConnection("127.0.0.1", 6666)

    def test_available_port_never_attempts_speculative_connect(self):
        server = object.__new__(fw.ManagedOpenOCD)
        server.timeout = 1
        server._port_available = lambda: True
        with patch.object(fw, "TclConnection") as connection:
            server._stop_existing()
            server._wait_port_closed()
        connection.assert_not_called()


class ProgressTests(unittest.TestCase):
    @patch.object(fw.time, "sleep")
    def test_request_clears_stale_progress_and_only_completes_on_done(self, unused):
        busy = mailbox(fw.BUSY)
        busy[8] = 4096
        c = FakeConnection([busy, mailbox(fw.DONE)])
        updates = []
        fw.Writer(c).request(3, 0, 4096, progress=updates.append)
        self.assertTrue(any("write_memory 0x10d020 32 {0}" in command for command in c.commands))
        self.assertEqual(updates, [4095, 4096])

    @patch.object(fw.time, "sleep")
    def test_request_failure_never_reports_completion(self, unused):
        c = FakeConnection([mailbox(0x108)])
        updates = []
        with self.assertRaises(fw.WriterError):
            fw.Writer(c).request(3, 0, 4096, progress=updates.append)
        self.assertEqual(updates, [])

    def test_program_and_erase_aggregate_multiple_chunks(self):
        writer = fw.Writer(None)
        calls = []
        def request(command, offset, count, data=None, progress=None):
            calls.append((command, offset, count))
            progress(count)
        writer.request = request
        updates = []
        writer.transfer(3, 0, b'x'*5000, progress=updates.append)
        self.assertEqual(updates, [0, 4096, 5000])
        self.assertEqual(calls, [(3, 0, 4096), (3, 4096, 904)])
        updates.clear()
        writer.erase(0, 8192, progress=updates.append)
        self.assertEqual(updates, [0, 4096, 8192])

    def test_pending_bar_never_rounds_up_to_100_percent(self):
        output = io.StringIO()
        with contextlib.redirect_stderr(output):
            progress = fw.OperationProgress(4096, "Program")
            progress.update(4095)
        self.assertIn("99.9%", output.getvalue())
        self.assertNotIn("100.0%", output.getvalue())
        self.assertIn("[", output.getvalue())

    def test_exception_mode_preflight_still_requires_prepared_cpu(self):
        for mode in (0x11, 0x12, 0x17, 0x1b, 0x1f):
            c = FakeConnection([])
            def command(text):
                if text.startswith("dict get"):
                    return hex(mode)
                if text == "aarch64 mrc 15 0 1 0 0":
                    return "0"
                if text == "aarch64 mrc 15 0 9 1 1":
                    return "0x00100003"
                return ""
            c.command = command
            self.assertEqual(fw.Writer(c).check_cpu(), 0)


if __name__ == '__main__':
    unittest.main()
