"""Offline digest gate tests; never imports esptool or opens a serial port."""
import hashlib
import unittest
from unittest.mock import patch
from tools import rom_verify as rv


class FakeRom:
    CHIP_NAME = "ESP32-S3"
    IS_STUB = False
    sync_stub_detected = False

    def __init__(self, flash):
        self.flash = flash
        self.calls = []
        self.fault = None

    def flash_md5sum(self, offset, size):
        self.calls.append((offset, size))
        if self.fault and self.fault[0] == len(self.calls):
            result = self.fault[1]
            if isinstance(result, Exception):
                raise result
            return result
        return hashlib.md5(self.flash[offset:offset + size]).hexdigest()


class RomVerificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Different sectors allow incorrect range/coverage to be noticed.
        cls.original = b"".join(i.to_bytes(2, "little") * (rv.SECTOR_SIZE // 2)
                                for i in range(rv.FLASH_SIZE // rv.SECTOR_SIZE))
        cls.sha = hashlib.sha256(cls.original).hexdigest()
        cls.candidate = b"test" * (rv.APP0_RANGE_SIZE // 4)
        cls.candidate_sha = hashlib.sha256(cls.candidate).hexdigest()

    def test_exact_partition_and_independent_app_range(self):
        plan = rv.original_ranges()
        self.assertEqual(len(plan), 19)
        self.assertEqual(plan[-1], (18 * rv.CHUNK_SIZE, 46 * rv.SECTOR_SIZE))
        self.assertEqual(sum(n for _, n in plan), rv.FLASH_SIZE)
        self.assertTrue(all(a % rv.SECTOR_SIZE == n % rv.SECTOR_SIZE == 0
                            and 0 < n <= rv.CHUNK_SIZE for a, n in plan))
        rom = FakeRom(self.original)
        proof = rv.verify_original(rom, self.original, expected_sha256=self.sha)
        self.assertEqual(rom.calls, list(plan) + [(rv.APP0_OFFSET, rv.APP0_RANGE_SIZE)])
        self.assertEqual(proof, rv.Verification("original", rv.FLASH_SIZE, 20))

    def test_candidate_different_reference_and_no_adjacent_range(self):
        flash = (self.original[:rv.APP0_OFFSET] + self.candidate +
                 self.original[rv.APP0_OFFSET + len(self.candidate):])
        rom = FakeRom(flash)
        proof = rv.verify_candidate(rom, self.candidate, expected_sha256=self.candidate_sha.upper())
        self.assertEqual(proof, rv.Verification("candidate-app0", rv.APP0_RANGE_SIZE, 1))
        self.assertEqual(rom.calls, [(rv.APP0_OFFSET, rv.APP0_RANGE_SIZE)])
        with self.assertRaisesRegex(rv.VerificationError, "digest mismatch"):
            rv.verify_candidate(FakeRom(self.original), self.candidate, expected_sha256=self.candidate_sha)

    def test_local_reference_wrong_size_hash_type_stops_before_device(self):
        rom = FakeRom(self.original)
        for data, h in ((self.original[:-1], self.sha), (self.original, "0" * 64),
                        (self.original, True), (bytearray(self.original), self.sha)):
            with self.subTest(type=type(data).__name__):
                with self.assertRaisesRegex(rv.VerificationError, "invalid local reference"):
                    rv.verify_original(rom, data, expected_sha256=h)
        self.assertEqual(rom.calls, [])
        with self.assertRaises(rv.VerificationError):
            rv.verify_candidate(rom, self.candidate + b"x", expected_sha256=self.candidate_sha)
        self.assertEqual(rom.calls, [])

    def test_failed_intermediate_chunk_never_skip_retry_or_pass(self):
        for result in (TimeoutError(), OSError(), None, False, b"a" * 32, "bad", "0" * 32):
            with self.subTest(type=type(result).__name__):
                rom = FakeRom(self.original)
                rom.fault = (5, result)
                with self.assertRaises(rv.VerificationError) as error:
                    rv.verify_original(rom, self.original, expected_sha256=self.sha)
                self.assertEqual(error.exception.offset, 4 * rv.CHUNK_SIZE)
                self.assertEqual(len(rom.calls), 5)

    def test_tampered_final_sector_and_independent_app_check_fail(self):
        bad = self.original[:-1] + bytes([self.original[-1] ^ 1])
        rom = FakeRom(bad)
        with self.assertRaisesRegex(rv.VerificationError, "digest mismatch"):
            rv.verify_original(rom, self.original, expected_sha256=self.sha)
        self.assertEqual(len(rom.calls), 19)
        rom = FakeRom(self.original)
        rom.fault = (20, "0" * 32)
        with self.assertRaises(rv.VerificationError) as error:
            rv.verify_original(rom, self.original, expected_sha256=self.sha)
        self.assertEqual(error.exception.phase, "original-app0")
        self.assertEqual(len(rom.calls), 20)

    def test_malformed_partition_never_passes(self):
        plan = rv.original_ranges()
        for broken in (plan[:-1], (plan[0], plan[0]), (plan[1],),
                       ((0, rv.CHUNK_SIZE + rv.SECTOR_SIZE),),
                       ((0, 1),), ((0, 0),), ((0, rv.CHUNK_SIZE), (rv.CHUNK_SIZE + rv.SECTOR_SIZE, rv.SECTOR_SIZE))):
            with self.subTest(plan=broken[:2]):
                with patch.object(rv, "original_ranges", return_value=broken):
                    with self.assertRaises(rv.VerificationError):
                        rv.verify_original(FakeRom(self.original), self.original, expected_sha256=self.sha)

    def test_new_diagnostic_image_exact_226_sectors_validated_as_225_plus_one(self):
        extended = self.candidate + bytes([0x42]) * rv.SECTOR_SIZE
        sha = hashlib.sha256(extended).hexdigest()
        size = rv.APP0_EXTENDED_RANGE_SIZE
        flash = self.original[:rv.APP0_OFFSET] + extended + self.original[rv.APP0_OFFSET + size:]
        rom = FakeRom(flash)
        proof = rv.verify_candidate(rom, extended, expected_sha256=sha, app0_range_size=size)
        self.assertEqual(proof, rv.Verification("candidate-app0", size, 2))
        self.assertEqual(rom.calls, [(rv.APP0_OFFSET,rv.CHUNK_SIZE),
                                     (rv.APP0_OFFSET+rv.CHUNK_SIZE,rv.SECTOR_SIZE)])
        rom = FakeRom(self.original)
        proof = rv.verify_original(rom, self.original, expected_sha256=self.sha, app0_range_size=size)
        self.assertEqual(proof.ranges_verified, 21)
        self.assertEqual(rom.calls[-1], (rv.APP0_OFFSET+rv.CHUNK_SIZE,rv.SECTOR_SIZE))
        tampered = flash[:rv.APP0_OFFSET+size-1] + b"x" + flash[rv.APP0_OFFSET+size:]
        with self.assertRaises(rv.VerificationError) as err:
            rv.verify_candidate(FakeRom(tampered), extended, expected_sha256=sha, app0_range_size=size)
        self.assertEqual(err.exception.offset, rv.APP0_OFFSET+rv.CHUNK_SIZE)

    def test_unknown_range_cannot_expand_restore_area(self):
        for size in (True, 0, rv.APP0_RANGE_SIZE-1, rv.APP0_EXTENDED_RANGE_SIZE+rv.SECTOR_SIZE):
            rom = FakeRom(self.original)
            with self.assertRaisesRegex(rv.VerificationError, "unsupported bench range"):
                rv.verify_original(rom, self.original, expected_sha256=self.sha, app0_range_size=size)
            self.assertFalse(rom.calls)

    def test_reject_stub_or_wrong_chip_before_digest(self):
        for field, value in (("CHIP_NAME", "ESP32"), ("IS_STUB", True),
                             ("sync_stub_detected", True), ("IS_STUB", 0)):
            rom = FakeRom(self.original)
            setattr(rom, field, value)
            with self.assertRaisesRegex(rv.VerificationError, "not an ESP32-S3 ROM session"):
                rv.verify_original(rom, self.original, expected_sha256=self.sha)
            self.assertFalse(rom.calls)

    def test_forged_valid_digest_for_wrong_range_and_source_never_pass(self):
        rom = FakeRom(self.original)
        rom.fault = (2, hashlib.md5(self.original[:rv.CHUNK_SIZE]).hexdigest())
        with self.assertRaisesRegex(rv.VerificationError, "digest mismatch"):
            rv.verify_original(rom, self.original, expected_sha256=self.sha)
        self.assertEqual(len(rom.calls), 2)


if __name__ == "__main__":
    unittest.main()
