from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.fpe import FF31FormatCipher, FPEError
from app.keystore import KeyStore, KeyStoreError


def character_shape(value: str) -> list[str]:
    shape = []
    for char in value:
        if char.isdigit():
            shape.append("digit")
        elif "a" <= char <= "z":
            shape.append("lower")
        elif "A" <= char <= "Z":
            shape.append("upper")
        else:
            shape.append(char)
    return shape


class FF31Tests(unittest.TestCase):
    KEY = bytes.fromhex("2DE79D232DF5585D68CE47882AE256D6")
    TWEAK = "CBD09280979564"

    def setUp(self):
        self.cipher = FF31FormatCipher()

    def assert_round_trip(self, value: str, radix: str = "auto") -> str:
        encrypted = self.cipher.encrypt(value, self.KEY, self.TWEAK, radix)
        self.assertEqual(len(encrypted), len(value))
        self.assertEqual(character_shape(encrypted), character_shape(value))
        self.assertEqual(self.cipher.decrypt(encrypted, self.KEY, self.TWEAK, radix), value)
        return encrypted

    def test_phone_round_trip(self):
        self.assertNotEqual(self.assert_round_trip("13800138000", "10"), "13800138000")

    def test_acvp_ff3_1_aes_128_vector(self):
        # ACVP draft vector shipped with the reference FF3-1 implementation.
        self.assertEqual(self.cipher.encrypt("3992520240", self.KEY, self.TWEAK, "10"), "8901801106")

    def test_prc_id_keeps_terminal_x(self):
        encrypted = self.assert_round_trip("11010519900101123X", "10")
        self.assertTrue(encrypted.endswith("X"))

    def test_email_encrypts_only_local_part(self):
        encrypted = self.assert_round_trip("zhangsan@example.com")
        self.assertEqual(encrypted.split("@", 1)[1], "example.com")
        self.assertNotEqual(encrypted.split("@", 1)[0], "zhangsan")

    def test_letters_preserve_case_at_every_position(self):
        self.assert_round_trip("AbCdEfGh")

    def test_mixed_value_preserves_symbols_and_character_classes(self):
        encrypted = self.assert_round_trip("AB-123456-cdefgh")
        self.assertEqual(encrypted[2], "-")
        self.assertEqual(encrypted[9], "-")

    def test_authenticated_decrypt_rejects_wrong_key_and_tweak(self):
        envelope = self.cipher.encrypt_authenticated("13800138000", self.KEY, self.TWEAK, "10", "task:phone")
        self.assertEqual(
            self.cipher.decrypt_authenticated(
                envelope.value, self.KEY, self.TWEAK, envelope.integrity_tag, "10", "task:phone"
            ),
            "13800138000",
        )
        with self.assertRaises(FPEError):
            self.cipher.decrypt_authenticated(
                envelope.value, bytes.fromhex("00112233445566778899AABBCCDDEEFF"), self.TWEAK,
                envelope.integrity_tag, "10", "task:phone"
            )
        with self.assertRaises(FPEError):
            self.cipher.decrypt_authenticated(
                envelope.value, self.KEY, "00112233445566", envelope.integrity_tag, "10", "task:phone"
            )

    def test_short_domain_is_rejected(self):
        with self.assertRaises(FPEError):
            self.cipher.encrypt("abc", self.KEY, self.TWEAK)


class KeyStoreTests(unittest.TestCase):
    def test_wrapped_storage_binding_and_rotation(self):
        with tempfile.TemporaryDirectory() as folder:
            store = KeyStore(Path(folder))
            key_id = store.generate("task-a", "phone")
            database_bytes = (Path(folder) / "keys.db").read_bytes()
            self.assertNotIn(store.get(key_id, "task-a", "phone"), database_bytes)
            with self.assertRaises(KeyStoreError):
                store.get(key_id, "task-b", "phone")
            new_key_id = store.rotate(key_id)
            with self.assertRaises(KeyStoreError):
                store.get(key_id, "task-a", "phone")
            self.assertEqual(len(store.get(new_key_id, "task-a", "phone")), 16)


if __name__ == "__main__":
    unittest.main()
