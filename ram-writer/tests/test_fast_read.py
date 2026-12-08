import contextlib
import io
import pathlib
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import flash_writer as fw


class MemoryConnection:
    def __init__(self):
        self.commands = []
        self.reads = []
        self.fail_at = None

    def command(self, command):
        self.commands.append(command)
        raise AssertionError("mapped reads must not resume CPU0")

    def read(self, address, count):
        self.reads.append((address, count))
        if self.fail_at is not None and len(self.reads) == self.fail_at:
            raise fw.WriterError("injected transport failure")
        return bytes((address+i) & 255 for i in range(count))


def mapped_writer(connection):
    writer = fw.Writer(connection)
    writer.capabilities = fw.CAP_MAPPED_READ
    requests = []
    def request(command, offset, length):
        requests.append((command, offset, length))
        result = [0] * 16
        result[10] = fw.BASE
        return result
    writer.request = request
    return writer, requests


class BulkTransportTests(unittest.TestCase):
    def connection(self):
        connection = object.__new__(fw.TclConnection)
        connection.commands = []
        def command(text):
            connection.commands.append(text)
            _, address, bits, count = text.split()
            address, bits, count = int(address, 0), int(bits), int(count)
            width = bits // 8
            return " ".join(str(int.from_bytes(
                bytes((address+i*width+j) & 255 for j in range(width)), "little"))
                for i in range(count))
        connection.command = command
        return connection

    def test_16k_read_is_one_word_request_with_correct_byte_order(self):
        connection = self.connection()
        result = connection.read(fw.BASE, fw.READ_BLOCK)
        self.assertEqual(result, bytes(range(256)) * (fw.READ_BLOCK // 256))
        self.assertEqual(connection.commands, ["read_memory 0x60000000 32 4096"])
        # The previous 256-byte transport needed 64 round trips here.
        self.assertEqual(len(connection.commands), 1)

    def test_unaligned_and_short_reads_never_touch_outside_range(self):
        for start in range(4):
            for size in (1, 2, 3, 4, 5, 7, 17, fw.READ_BLOCK+5):
                with self.subTest(start=start, size=size):
                    connection = self.connection()
                    result = connection.read(fw.BASE+start, size)
                    self.assertEqual(result, bytes((start+i) & 255 for i in range(size)))
                    for command in connection.commands:
                        _, address, bits, count = command.split()
                        address, bits, count = int(address, 0), int(bits), int(count)
                        self.assertGreaterEqual(address, fw.BASE+start)
                        self.assertLessEqual(address+bits//8*count, fw.BASE+start+size)
                        if bits == 32:
                            self.assertEqual(address % 4, 0)

    def test_malformed_word_responses_fail(self):
        for reply in ("", "1 2", "bad", "-1", "4294967296"):
            with self.subTest(reply=reply):
                connection = self.connection()
                connection.command = lambda unused: reply
                with self.assertRaises(fw.WriterError):
                    connection.read(fw.BASE, 4)


class StreamTests(unittest.TestCase):
    def test_map_once_then_read_above_16m_with_no_resume(self):
        connection = MemoryConnection()
        writer, requests = mapped_writer(connection)
        length = fw.READ_BLOCK * 2 + 5
        result = b"".join(writer.read_blocks(0x61000003, length))
        self.assertEqual(requests, [(6, 0x01000003, length)])
        self.assertEqual(connection.reads, [(0x61000003, fw.READ_BLOCK),
                         (0x61004003, fw.READ_BLOCK), (0x61008003, 5)])
        self.assertEqual(result, bytes((3+i) & 255 for i in range(length)))
        self.assertEqual(connection.commands, [])

    def test_direct_mode_works_without_new_firmware(self):
        connection = MemoryConnection()
        writer, requests = mapped_writer(connection)
        writer.capabilities = 0
        result = b"".join(writer.read_blocks(0x60001000, fw.CHUNK+3, "direct"))
        self.assertEqual(requests, [(5, 0x1000, fw.CHUNK), (5, 0x2000, 3)])
        self.assertEqual(connection.reads, [(fw.BUFFER, fw.CHUNK), (fw.BUFFER, 3)])
        self.assertEqual(len(result), fw.CHUNK+3)

    def test_old_firmware_or_failed_map_does_not_truncate_existing_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "backup.bin"
            for kind in ("old", "failure", "wrong-base"):
                with self.subTest(kind=kind):
                    path.write_bytes(b"previous backup")
                    writer, _ = mapped_writer(MemoryConnection())
                    if kind == "old":
                        writer.capabilities = 0
                    elif kind == "failure":
                        def fail(*unused):
                            raise fw.WriterError("map mismatch")
                        writer.request = fail
                    else:
                        writer.request = lambda *unused: [0]*16
                    with self.assertRaises(fw.WriterError):
                        writer.read_to_file(path, 0, 256)
                    self.assertEqual(path.read_bytes(), b"previous backup")

    def test_completed_blocks_are_flushed_before_next_read(self):
        connection = MemoryConnection()
        writer, _ = mapped_writer(connection)
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "backup.bin"
            progress = []
            def check_progress(completed):
                progress.append(completed)
                self.assertEqual(path.stat().st_size, completed)
            length = fw.READ_BLOCK + 7
            self.assertEqual(writer.read_to_file(path, 0, length, progress=check_progress), length)
            self.assertEqual(progress, [0, fw.READ_BLOCK, length])
            self.assertEqual(path.read_bytes(), bytes(i & 255 for i in range(length)))

    def test_transport_failure_keeps_partial_file_and_reports_incomplete(self):
        connection = MemoryConnection()
        connection.fail_at = 2
        writer, _ = mapped_writer(connection)
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "backup.bin"
            errors = io.StringIO()
            with contextlib.redirect_stderr(errors), self.assertRaisesRegex(fw.WriterError, "transport"):
                writer.read_to_file(path, 0, fw.READ_BLOCK*3)
            self.assertEqual(path.stat().st_size, fw.READ_BLOCK)
            self.assertIn(f"{fw.READ_BLOCK}/{fw.READ_BLOCK*3}", errors.getvalue())
            self.assertIn("INCOMPLETE", errors.getvalue())

    def test_short_blocks_are_not_written(self):
        connection = MemoryConnection()
        connection.read = lambda *unused: b"abc"
        writer, _ = mapped_writer(connection)
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "backup.bin"
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaisesRegex(fw.WriterError, "short"):
                writer.read_to_file(path, 0, 256)
            self.assertEqual(path.stat().st_size, 0)

    def test_interrupt_keeps_completed_blocks(self):
        connection = MemoryConnection()
        original = connection.read
        def interrupted(address, count):
            if connection.reads:
                raise KeyboardInterrupt
            return original(address, count)
        connection.read = interrupted
        writer, _ = mapped_writer(connection)
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "backup.bin"
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(KeyboardInterrupt):
                writer.read_to_file(path, 0, fw.READ_BLOCK*2)
            self.assertEqual(path.stat().st_size, fw.READ_BLOCK)

    def test_read_to_flash_end_and_bad_ranges(self):
        connection = MemoryConnection()
        writer, requests = mapped_writer(connection)
        self.assertEqual(len(b"".join(writer.read_blocks(fw.SIZE-1, 1))), 1)
        self.assertEqual(connection.reads, [(fw.BASE+fw.SIZE-1, 1)])
        for offset, length in ((fw.SIZE-1, 2), (-1, 1), (0, 0)):
            with self.assertRaises(fw.WriterError):
                writer.read_blocks(offset, length)
        self.assertEqual(len(requests), 1)

    def test_progress_reports_rate_and_completion(self):
        errors = io.StringIO()
        with patch.object(fw.time, "monotonic", side_effect=[0, 0, 0.1, 1, 2]), \
             contextlib.redirect_stderr(errors):
            progress = fw.ReadProgress(2048)
            progress.update(0)
            progress.update(100)
            progress.update(1024)
            progress.update(2048)
        self.assertIn("100.0%", errors.getvalue())
        self.assertIn("KiB/s", errors.getvalue())
        self.assertEqual(len(errors.getvalue().splitlines()), 3)


if __name__ == "__main__":
    unittest.main()
