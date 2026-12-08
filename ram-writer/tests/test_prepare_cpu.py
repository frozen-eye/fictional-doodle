import contextlib
import io
import pathlib
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import flash_writer as fw


def geometry(sets, ways, line_bytes=64):
    # Construct architectural CCSIDR independently of the operand generator.
    return ((sets - 1) << 13) | ((ways - 1) << 3) | (line_bytes.bit_length() - 5)


class CpuConnection:
    def __init__(self, *, cpsr=0x20000033, midr=0x411fd133, sctlr=0x30c5183d,
                 clidr=3, cache_ids=None, readback=None, fail=None):
        self.cpsr, self.midr, self.sctlr = cpsr, midr, sctlr
        self.clidr = clidr
        self.selector = 1
        self.original_selector = self.selector
        self.cache_ids = cache_ids or {0: geometry(128, 4)}
        self.readback = readback
        self.fail = fail
        self.commands = []
        self.sctlr_written = False
        self.closed = False

    def command(self, command):
        self.commands.append(command)
        if command == self.fail:
            self.fail = None
            raise fw.WriterError('injected CP15 failure')
        if command.startswith(('read_memory', 'write_memory', 'resume', 'step')):
            raise AssertionError('preparation must never access RAM or execute firmware')
        if command.startswith('dict get'):
            return hex(self.cpsr)
        if command == 'aarch64 mrc 15 0 0 0 0':
            return hex(self.midr)
        if command == 'aarch64 mrc 15 0 1 0 0':
            return hex(self.readback if self.sctlr_written and self.readback is not None else self.sctlr)
        if command == 'aarch64 mrc 15 1 0 0 1':
            return hex(self.clidr)
        if command == 'aarch64 mrc 15 2 0 0 0':
            return hex(self.selector)
        if command == 'aarch64 mrc 15 1 0 0 0':
            return hex(self.cache_ids[self.selector])
        if command.startswith('aarch64 mcr 15 2 0 0 0 '):
            self.selector = int(command.split()[-1], 0)
        if command.startswith('aarch64 mcr 15 0 1 0 0 '):
            self.sctlr = int(command.split()[-1], 0)
            self.sctlr_written = True
        return ''

    def write(self, *args):
        raise AssertionError('no RAM download permitted')

    def close(self):
        self.closed = True


class CacheGeometryTests(unittest.TestCase):
    def test_exact_operands_for_small_four_way_cache(self):
        # 2 sets, 4 ways, 64-byte lines, level 0. Way lives in bits31:30.
        expected = [0xc0000040, 0xc0000000, 0x80000040, 0x80000000,
                    0x40000040, 0x40000000, 0x40, 0]
        self.assertEqual(fw.cache_operands(0, geometry(2, 4)), expected)

    def test_direct_mapped_cache_has_no_shift_by_32_operand(self):
        self.assertEqual(fw.cache_operands(2, geometry(3, 1, 32)), [0x44, 0x24, 0x04])

    def test_three_way_cache_uses_ceil_log_way_encoding(self):
        self.assertEqual(fw.cache_operands(0, geometry(1, 3)), [0x80000000, 0x40000000, 0])

    def test_limit_geometry_is_unique_and_bounded(self):
        operands = fw.cache_operands(0, geometry(8192, 8))
        self.assertEqual(len(operands), 65536)
        self.assertEqual(len(set(operands)), 65536)
        self.assertTrue(all(0 <= value <= 0xffffffff for value in operands))

    def test_bad_geometry_rejected(self):
        for level, ccsidr in [(-1, 0), (7, 0), (0, geometry(1, 17)),
                              (0, geometry(8193, 1)), (0, geometry(8192, 16))]:
            with self.subTest(level=level, ccsidr=ccsidr):
                with self.assertRaises(fw.WriterError):
                    fw.cache_operands(level, ccsidr)


class PreparationTests(unittest.TestCase):
    def test_success_maintenance_precedes_disable_and_never_touches_ram(self):
        c = CpuConnection(cache_ids={0: geometry(2, 4)})
        original = c.sctlr
        actual = fw.Writer(c).prepare_cpu()
        self.assertEqual(actual, original & ~0x1005)
        self.assertEqual(c.selector, c.original_selector)
        cmds = c.commands
        clean = [i for i, cmd in enumerate(cmds) if cmd.startswith('aarch64 mcr 15 0 7 14 2 ')]
        self.assertEqual(len(clean), 8)
        disable = next(i for i, cmd in enumerate(cmds) if cmd.startswith('aarch64 mcr 15 0 1 0 0 '))
        self.assertLess(max(clean), disable)
        self.assertEqual(cmds[min(clean)-1], 'aarch64 mcr 15 0 7 10 4 0')
        self.assertEqual(cmds[max(clean)+1], 'aarch64 mcr 15 0 7 10 4 0')
        self.assertEqual(cmds[disable+1], 'aarch64 mcr 15 0 7 5 4 0')
        self.assertIn('aarch64 mcr 15 0 7 5 0 0', cmds)
        self.assertIn('aarch64 mcr 15 0 7 5 6 0', cmds)
        self.assertIn(f'reg cpsr {0x20000033 | 0x1c0:#x}', cmds)
        self.assertFalse(any(cmd.startswith(('read_memory', 'write_memory', 'resume', 'step')) for cmd in cmds))

    def test_instruction_only_cache_needs_no_data_setway(self):
        c = CpuConnection(clidr=1)
        fw.Writer(c).prepare_cpu()
        self.assertFalse(any(cmd.startswith('aarch64 mcr 15 0 7 14 2 ') for cmd in c.commands))

    def test_multiple_data_levels_include_level_field(self):
        c = CpuConnection(clidr=3 | (4 << 3), cache_ids={0: geometry(1, 1), 2: geometry(1, 1)})
        fw.Writer(c).prepare_cpu()
        self.assertIn('aarch64 mcr 15 0 7 14 2 0', c.commands)
        self.assertIn('aarch64 mcr 15 0 7 14 2 2', c.commands)

    def test_svc_and_processor_guards_precede_mutations(self):
        for kwargs in ({'cpsr': 0x1a}, {'midr': 0x410fc090}):
            c = CpuConnection(**kwargs)
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(fw.WriterError):
                    fw.Writer(c).prepare_cpu()
                self.assertFalse(any(cmd.startswith(('aarch64 mcr', 'reg cpsr')) for cmd in c.commands))

    def test_geometry_failure_restores_selector_without_sctlr_write(self):
        for kwargs in ({'clidr': 5}, {'cache_ids': {0: geometry(1, 17)}}):
            c = CpuConnection(**kwargs)
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(fw.WriterError):
                    fw.Writer(c).prepare_cpu()
                self.assertEqual(c.selector, c.original_selector)
                self.assertFalse(c.sctlr_written)
                self.assertEqual(c.commands[-1], 'aarch64 mcr 15 0 7 5 4 0')

    def test_cache_id_read_failure_restores_selector(self):
        c = CpuConnection(fail='aarch64 mrc 15 1 0 0 0')
        with self.assertRaisesRegex(fw.WriterError, 'injected'):
            fw.Writer(c).prepare_cpu()
        self.assertEqual(c.selector, c.original_selector)
        self.assertFalse(c.sctlr_written)

    def test_readback_failure_is_reported_without_resume(self):
        c = CpuConnection(readback=0x30c5183d, cache_ids={0: geometry(1, 1)})
        with self.assertRaisesRegex(fw.WriterError, 'readback'):
            fw.Writer(c).prepare_cpu()
        self.assertFalse(any(cmd.startswith('resume') for cmd in c.commands))

    def test_cli_prepare_requires_no_writer_file_and_closes_connection(self):
        c = CpuConnection(cache_ids={0: geometry(1, 1)})
        out = io.StringIO()
        with patch.object(fw, 'TclConnection', return_value=c), contextlib.redirect_stdout(out):
            result = fw.main(['--external-openocd', '--exclusive-board', 'prepare-cpu'])
        self.assertEqual(result, 0)
        self.assertTrue(c.closed)
        self.assertIn('restart', out.getvalue().lower())
        self.assertFalse(any(cmd.startswith(('read_memory', 'write_memory', 'resume')) for cmd in c.commands))


if __name__ == '__main__':
    unittest.main()
