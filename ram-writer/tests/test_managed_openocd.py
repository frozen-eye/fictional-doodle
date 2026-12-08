import contextlib
import io
import json
import pathlib
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import flash_writer as fw


class ManagedPolicyTests(unittest.TestCase):
    def test_prepare_restart_check_order_and_retry(self):
        for restored in (False, True):
            events = []
            server = Mock()
            server.open.side_effect = lambda: "initial"
            server.restart.side_effect = lambda: events.append("restart") or "new"
            def prepare(writer):
                events.append("prepare")
                return 0x30c50838
            checks = iter([fw.CpuNotPreparedError("restored"), None] if restored else [None])
            def check(writer):
                events.append("check")
                error = next(checks)
                if error:
                    raise error
            with patch.object(fw.Writer, "prepare_cpu", prepare), patch.object(fw.Writer, "check_cpu", check), \
                 contextlib.redirect_stderr(io.StringIO()):
                result = fw.prepared_writer(server, 30)
            self.assertEqual(result.connection, "new")
            self.assertEqual(events, ["prepare", "restart", "check"]*(2 if restored else 1))

    def test_non_cache_state_error_is_not_retried(self):
        server = Mock()
        with patch.object(fw.Writer, "prepare_cpu", return_value=0), \
             patch.object(fw.Writer, "check_cpu", side_effect=fw.WriterError("bad BTCM")), \
             contextlib.redirect_stderr(io.StringIO()), self.assertRaisesRegex(fw.WriterError, "BTCM"):
            fw.prepared_writer(server, 30)
        self.assertEqual(server.restart.call_count, 1)

    def test_missing_executable_and_remote_host_fail_before_connection(self):
        with patch.object(fw, "TclConnection") as connection:
            with self.assertRaisesRegex(fw.WriterError, "local host"):
                fw.ManagedOpenOCD("192.0.2.1", 6666, "missing", "missing", "test.log")
            with self.assertRaisesRegex(fw.WriterError, "not found"):
                fw.ManagedOpenOCD("localhost", 6666, "/nonexistent/openocd", "missing", "test.log")
            connection.assert_not_called()

    def test_interrupt_in_managed_operation_stops_server(self):
        manager = Mock()
        writer = Mock()
        writer.start.side_effect = KeyboardInterrupt
        with patch.object(fw.pathlib.Path, "read_bytes", return_value=b"writer"), \
             patch.object(fw, "ManagedOpenOCD", return_value=manager), \
             patch.object(fw, "prepared_writer", return_value=writer), \
             contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(fw.main(["--writer", "writer.bin", "--exclusive-board", "probe"]), 130)
        manager.stop.assert_called_once()

    def test_invalid_firmware_does_not_launch_or_stop_any_server(self):
        with patch.object(fw.pathlib.Path, "read_bytes", return_value=b""), \
             patch.object(fw, "ManagedOpenOCD") as manager, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(fw.main(["--writer", "writer.bin", "--exclusive-board", "probe"]), 1)
        manager.assert_not_called()


@unittest.skipUnless(sys.platform.startswith("linux"), "real subprocess fixture uses a POSIX executable")
class ProcessLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="writer lifecycle ")
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        self.executable = self.root / "fake openocd"
        fixture = pathlib.Path(__file__).with_name("fake_openocd.py").read_text()
        self.executable.write_text("#!"+sys.executable+"\n"+fixture)
        self.executable.chmod(0o755)
        self.config = self.root / "board config.json"
        self.log = self.root / "server log.txt"
        self.image = self.root / "writer.bin"
        self.image.write_bytes(b"not executed by the fake server")
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            self.port = reservation.getsockname()[1]
        self.config.write_text("{}")

    def state(self):
        return json.loads(self.config.read_text())

    def manager(self, timeout=1):
        manager = fw.ManagedOpenOCD("127.0.0.1", self.port, str(self.executable),
                                   self.config, self.log, timeout)
        self.addCleanup(manager.stop)
        return manager

    def run_main(self, operation="probe", extra=()):
        out, err = io.StringIO(), io.StringIO()
        args = ["--host", "127.0.0.1", "--port", str(self.port), "--openocd", str(self.executable),
                "--openocd-config", str(self.config), "--openocd-log", str(self.log),
                "--server-timeout", "1", "--writer", str(self.image), "--exclusive-board", operation, *extra]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            result = fw.main(args)
        return result, out.getvalue(), err.getvalue()

    def assert_port_closed(self):
        with self.assertRaises(ConnectionRefusedError):
            socket.create_connection(("127.0.0.1", self.port), timeout=0.2)

    def test_real_start_prepare_restart_probe_and_cleanup(self):
        result, out, err = self.run_main()
        self.assertEqual(result, 0, err)
        self.assertIn("JEDEC c2351a", out)
        state = self.state()
        self.assertEqual(state["starts"], 2)
        self.assertEqual(state["sctlr"], 0x30c50838)
        writes = [phase for phase, command in state["events"] if command.startswith("write_memory")]
        self.assertTrue(writes)
        self.assertEqual(set(writes), {2})
        self.assertEqual(state["events"][-2:],[ [2, "halt"], [2, "shutdown"] ])
        self.assertNotIn("reset", " ".join(command for _, command in state["events"]))
        self.assert_port_closed()

    def test_listener_before_target_ready_is_retried(self):
        self.config.write_text(json.dumps({"startup_halt_failures": 2}))
        result, _, err = self.run_main()
        self.assertEqual(result, 0, err)
        self.assertEqual(self.state()["startup_halt_failures"], 0)
        self.assert_port_closed()

    def test_restore_once_repeats_before_any_download(self):
        self.config.write_text(json.dumps({"restore_once": True}))
        result, _, err = self.run_main()
        self.assertEqual(result, 0, err)
        self.assertEqual(self.state()["starts"], 3)
        writes = [phase for phase, command in self.state()["events"] if command.startswith("write_memory")]
        self.assertEqual(set(writes), {3})
        self.assert_port_closed()

    def test_persistent_restore_is_bounded_and_never_downloads(self):
        self.config.write_text(json.dumps({"restore_always": True}))
        result, _, err = self.run_main()
        self.assertEqual(result, 1)
        self.assertIn("SCTLR", err)
        self.assertEqual(self.state()["starts"], 3)
        self.assertFalse(any(command.startswith("write_memory") for _, command in self.state()["events"]))
        self.assert_port_closed()

    def test_prepare_failure_stops_owned_process_without_download(self):
        self.config.write_text(json.dumps({"fail_prepare": True}))
        result, _, err = self.run_main()
        self.assertEqual(result, 1)
        self.assertIn("injected preparation failure", err)
        self.assertEqual(self.state()["starts"], 1)
        self.assertFalse(any(command.startswith("write_memory") for _, command in self.state()["events"]))
        self.assert_port_closed()

    def test_prepare_only_requires_no_binary_and_restarts(self):
        self.image.unlink()
        result, _, err = self.run_main("prepare-cpu")
        self.assertEqual(result, 0, err)
        self.assertEqual(self.state()["starts"], 2)
        self.assertFalse(any(command.startswith("write_memory") for _, command in self.state()["events"]))
        self.assert_port_closed()

    def test_program_erase_write_verify_follow_restart(self):
        payload = self.root / "application.bin"
        payload.write_bytes(bytes(range(256)))
        result, _, err = self.run_main("program", ["--offset", "0x60000000", "--erase", str(payload)])
        self.assertEqual(result, 0, err)
        requests = [command for _, command in self.state()["events"] if command.startswith("write_memory 0x10d008")]
        self.assertEqual([int(command.split("{")[1].split()[0]) for command in requests], [1, 2, 7, 4])
        self.assert_port_closed()

    def test_old_firmware_is_rejected_before_erase(self):
        self.config.write_text(json.dumps({"capabilities": 0}))
        payload = self.root / "application.bin"
        payload.write_bytes(bytes(range(256)))
        result, _, err = self.run_main("program", ["--offset", "0", "--erase", str(payload)])
        self.assertEqual(result, 1)
        self.assertIn("rebuild ram-writer.bin", err)
        requests = [command for _, command in self.state()["events"] if command.startswith("write_memory 0x10d008")]
        self.assertEqual(len(requests), 1)  # initialization only, no erase
        self.assert_port_closed()

    def test_direct_program_mode_remains_available(self):
        self.config.write_text(json.dumps({"capabilities": 0}))
        payload = self.root / "application.bin"
        payload.write_bytes(bytes(range(256)))
        result, _, err = self.run_main("program", ["--offset", "0", "--program-mode", "direct", str(payload)])
        self.assertEqual(result, 0, err)
        requests = [command for _, command in self.state()["events"] if command.startswith("write_memory 0x10d008")]
        self.assertEqual([int(command.split("{")[1].split()[0]) for command in requests], [1, 3, 4])
        self.assert_port_closed()

    def test_startup_exit_and_timeout_cleanup(self):
        for settings, expected in (({"exit": 3}, "status 3"), ({"no_listen": True}, "startup timeout")):
            with self.subTest(settings=settings):
                self.config.write_text(json.dumps(settings))
                manager = self.manager(timeout=0.3)
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaisesRegex(fw.WriterError, expected):
                    manager.open()
                self.assertIsNone(manager.process)
                self.assert_port_closed()

    def test_session_marker_mismatch_never_sends_halt_or_shutdown(self):
        self.config.write_text(json.dumps({"token_override": "not-the-child-session"}))
        manager = self.manager(timeout=0.3)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaisesRegex(fw.WriterError, "another server"):
            manager.open()
        self.assertFalse(any(command in ("halt", "shutdown") for _, command in self.state()["events"]))
        self.assert_port_closed()

    def launch_external(self):
        process = subprocess.Popen([str(self.executable), "-c", f"tcl_port {self.port}",
                    "-c", "set __ram_writer_session external", "-f", str(self.config)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        def cleanup():
            if process.poll() is None:
                process.terminate()
            process.wait(timeout=3)
        self.addCleanup(cleanup)
        deadline = time.monotonic()+2
        while True:
            try:
                connection = fw.TclConnection("127.0.0.1", self.port)
                connection.close()
                return process
            except ConnectionRefusedError:
                if time.monotonic() > deadline:
                    self.fail("fixture did not start")
                time.sleep(0.01)

    def test_existing_unknown_service_is_not_stopped(self):
        self.config.write_text(json.dumps({"version": "unrelated service"}))
        process = self.launch_external()
        manager = self.manager()
        with self.assertRaisesRegex(fw.WriterError, "not an identified OpenOCD"):
            manager.open()
        self.assertIsNone(process.poll())
        self.assertFalse(any(command in ("halt", "shutdown") for _, command in self.state()["events"]))

    def test_existing_different_target_is_not_stopped(self):
        self.config.write_text(json.dumps({"wrong_target": True}))
        process = self.launch_external()
        manager = self.manager()
        with self.assertRaisesRegex(fw.WriterError, "unknown target"):
            manager.open()
        self.assertIsNone(process.poll())
        self.assertFalse(any(command in ("halt", "shutdown") for _, command in self.state()["events"]))

    def test_identified_existing_server_is_gracefully_replaced(self):
        external = self.launch_external()
        result, _, err = self.run_main()
        self.assertEqual(result, 0, err)
        self.assertEqual(external.wait(timeout=2), 0)
        self.assertEqual(self.state()["starts"], 3)
        self.assertIn([1, "halt"], self.state()["events"])
        self.assertIn([1, "shutdown"], self.state()["events"])
        self.assert_port_closed()


if __name__ == "__main__":
    unittest.main()
