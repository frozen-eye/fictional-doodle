import pathlib
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
import flash_writer as fw
from test_flash_writer import FakeConnection, mailbox


class AtomicTransportTests(unittest.TestCase):
    def test_4k_word_upload_uses_four_bounded_requests(self):
        c=object.__new__(fw.TclConnection)
        commands=[]
        c.command=lambda text: commands.append(text) or ""
        c.write(fw.BUFFER, b'\xff'*4096)
        self.assertEqual(len(commands),4)
        self.assertTrue(all(' 32 {' in command for command in commands))
        self.assertTrue(all(len(command)+160<4096 for command in commands))

    def test_unaligned_word_upload_preserves_exact_range_and_order(self):
        for start in range(4):
            for length in (0,1,2,3,4,5,1023,1024,1027,4101):
                c=object.__new__(fw.TclConnection)
                memory={}
                def command(text):
                    _,address,width=text.split('{')[0].split()
                    address=int(address,0); size=int(width)//8
                    values=[int(value) for value in text.split('{')[1].rstrip('}').split()]
                    for i,value in enumerate(values):
                        for j,byte in enumerate(value.to_bytes(size,'little')):
                            memory[address+i*size+j]=byte
                    return ""
                c.command=command
                payload=bytes((i*17+231)&255 for i in range(length))
                c.write(fw.BUFFER+start,payload)
                self.assertEqual(memory,{fw.BUFFER+start+i:byte for i,byte in enumerate(payload)})

    def test_poll_script_has_identity_and_busy_guards(self):
        c=object.__new__(fw.TclConnection)
        commands=[]
        expected=mailbox(fw.BUSY)
        c.command=lambda text: commands.append(text) or ' '.join(map(str,expected))
        self.assertEqual(c.poll_mailbox(),expected)
        self.assertEqual(len(commands),1)
        self.assertIn('halt; set __fw_mailbox [read_memory',commands[0])
        self.assertIn('[llength $__fw_mailbox] == 16',commands[0])
        self.assertIn(f'[lindex $__fw_mailbox 0] == {fw.MAGIC}',commands[0])
        self.assertIn('[lindex $__fw_mailbox 3] == 1} {resume}',commands[0])

    @patch.object(fw.time,'sleep')
    def test_busy_polls_allow_increasing_run_intervals(self,sleep):
        c=FakeConnection([mailbox(fw.BUSY) for unused in range(4)]+[mailbox(fw.DONE)])
        fw.Writer(c).request(4,0,4096)
        self.assertEqual([call.args[0] for call in sleep.call_args_list],[0.05,0.1,0.2,0.25,0.25])
        self.assertEqual(c.commands.count('poll_busy'),4)
        self.assertNotIn('halt',c.commands)

    @patch.object(fw.time,'sleep')
    def test_unknown_mailbox_is_left_halted(self,unused):
        result=mailbox(fw.BUSY); result[0]=0
        c=FakeConnection([result])
        with self.assertRaisesRegex(fw.WriterError,'identity'):
            fw.Writer(c).request(7,0,4096)
        self.assertEqual(c.commands[-1],'poll_halted')


if __name__=='__main__':
    unittest.main()
