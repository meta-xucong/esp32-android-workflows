import unittest
from dataclasses import replace

from phoneflow.device.hardware_contract import (
    Context, ContractError, ContractSession, ReceiptState, permit_fits_host_deadline,
)


class ContractTest(unittest.TestCase):
    def setUp(self):
        self.time = 1.0
        self.context = Context("mock-board", "mock-device", "boot", "session", 1)
        self.receiver = ContractSession(self.context, lambda: self.time, max_window=2)

    def test_late_delivery_before_cancel_is_rejected(self):
        permit = self.receiver.prepare(self.context, "one")
        self.time += 2
        with self.assertRaises(ContractError):
            self.receiver.execute(permit)
        self.assertEqual(self.receiver.status("one"), ReceiptState.REJECTED)
        self.assertIsNone(self.receiver.cancel(self.context))

    def test_cancel_arrives_first_and_late_frame_rejected(self):
        permit = self.receiver.prepare(self.context, "one")
        self.assertEqual(self.receiver.cancel(self.context), ReceiptState.REJECTED)
        with self.assertRaises(ContractError):
            self.receiver.execute(permit)

    def test_repeat_and_lost_release_do_not_replay(self):
        permit = self.receiver.prepare(self.context, "one")
        self.assertEqual(self.receiver.execute(permit), ReceiptState.DISPATCHED)
        with self.assertRaises(ContractError):
            self.receiver.execute(permit)
        self.assertEqual(self.receiver.cancel(self.context), ReceiptState.UNKNOWN)
        with self.assertRaises(ContractError):
            self.receiver.prepare(self.context, "next")
        self.assertEqual(self.receiver.status("one"), ReceiptState.UNKNOWN)

    def test_forged_deadline_or_new_boot(self):
        permit = self.receiver.prepare(self.context, "one")
        for bad in (replace(permit, board_deadline=999), replace(permit, context=replace(self.context, boot_id="other"))):
            with self.assertRaises(ContractError):
                self.receiver.execute(bad)
        self.assertEqual(self.receiver.execute(permit), ReceiptState.DISPATCHED)
        self.assertEqual(self.receiver.release(permit,confirmed=True), ReceiptState.RELEASED)
        with self.assertRaises(ContractError):
            self.receiver.prepare(self.context, "one")

    def test_wrong_device_and_strict_generation(self):
        with self.assertRaises(ContractError):
            self.receiver.prepare(replace(self.context,device_id="other"), "one")
        with self.assertRaises(ContractError):
            replace(self.context,generation=True)
        for invalid in (1, 3, True, "2"):
            with self.subTest(protocol=invalid), self.assertRaises(ContractError):
                replace(self.context, protocol=invalid)

    def test_delayed_prepare_ack_cannot_extend_host_deadline(self):
        self.assertFalse(permit_fits_host_deadline(ack_received=10, receiver_window=2, host_deadline=12, margin=.2))
        self.assertTrue(permit_fits_host_deadline(ack_received=10, receiver_window=.5, host_deadline=12, margin=.2))
        short = self.receiver.prepare(self.context, 'short', requested_window=.5)
        self.time += .5
        with self.assertRaises(ContractError):
            self.receiver.execute(short)