"""Machine-code regressions for the compiled UID-sync frame inspection."""
import struct
import unittest

from test_kernel_stack_budget import a64_entry_stack


def code(*words):
    return struct.pack('<' + 'I' * len(words), *words)


class EntryStackTest(unittest.TestCase):
    def test_fixed_sub_and_pair_reservations(self):
        frame, _ = a64_entry_stack(code(0xd503233f, 0xa9ba7bfd, 0xd10cc3ff, 0x94000000))
        self.assertEqual(frame, 912)

    def test_parameter_check_before_real_compiled_prologue(self):
        # The rebuilt modern-authority grant returns EINVAL without a frame,
        # and reserves 16 bytes only on its valid-input path.
        frame, evidence = a64_entry_stack(code(
            0xb40000e0, 0xd503233f, 0xa9bf7bfd, 0x910003fd,
            0x94000000, 0xa8c17bfd, 0xd50323bf, 0xd65f03c0))
        self.assertEqual(frame, 16)
        self.assertIn('0008: a9bf7bfd', evidence)

    def test_taken_branch_reservation(self):
        frame, _ = a64_entry_stack(code(0xb4000040, 0xd65f03c0, 0xd10083ff, 0x94000000))
        self.assertEqual(frame, 32)

    def test_alternative_frames_use_maximum(self):
        frame, _ = a64_entry_stack(code(
            0xb4000060, 0xd10083ff, 0x94000000, 0xd10103ff, 0x94000000))
        self.assertEqual(frame, 64)

    def test_direct_branch_to_prologue(self):
        self.assertEqual(a64_entry_stack(code(0x14000002, 0xd65f03c0, 0xd10083ff, 0x94000000))[0], 32)

    def test_external_tail_relocation(self):
        self.assertEqual(a64_entry_stack(code(0x14000000), {0})[0], 0)

    def test_flags_do_not_change_sp(self):
        self.assertEqual(a64_entry_stack(code(0xf100001f, 0xd65f03c0))[0], 0)

    def test_single_register_writeback(self):
        self.assertEqual(a64_entry_stack(code(0xf81f0ffe, 0x94000000))[0], 16)

    def test_dynamic_sp_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'dynamic SP'):
            a64_entry_stack(code(0xcb2063ff, 0x94000000))

    def test_late_reservation_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'outside the inspected entry paths'):
            a64_entry_stack(code(0x94000000, 0xd10083ff, 0xd65f03c0))

    def test_growing_stack_loop_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'growing entry stack'):
            a64_entry_stack(code(0xd10083ff, 0x17ffffff))

    def test_conditional_branch_outside_function_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'leaves the function'):
            a64_entry_stack(code(0xb4000100, 0xd65f03c0))


if __name__ == '__main__':
    unittest.main()
