from __future__ import annotations

import unittest

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from app.algorithms import TransformError, decrypt_authenticated, encrypt_authenticated, mask_value, salted_sha256


class AlgorithmTests(unittest.TestCase):
    def test_sm4_standard_block_vector(self):
        key = bytes.fromhex("0123456789abcdeffedcba9876543210")
        encryptor = Cipher(algorithms.SM4(key), modes.ECB()).encryptor()
        result = encryptor.update(key) + encryptor.finalize()
        self.assertEqual(result.hex(), "681edf34d206965e86b3e94f536e4246")

    def test_authenticated_aes_and_sm4_roundtrip_and_reject_wrong_binding(self):
        for algorithm in ("aes-128", "sm4"):
            with self.subTest(algorithm=algorithm):
                key = bytes(range(16))
                value = "张三: 13800138000"
                encrypted = encrypt_authenticated(value, key, algorithm, "task:field")
                self.assertTrue(encrypted.startswith(f"{algorithm}:gcm:"))
                self.assertNotIn(value, encrypted)
                self.assertNotEqual(encrypt_authenticated(value, key, algorithm, "task:field"), encrypted)
                self.assertEqual(decrypt_authenticated(encrypted, key, algorithm, "task:field"), value)
                for wrong_key, binding, ciphertext in (
                    (bytes([1] * 16), "task:field", encrypted),
                    (key, "task:other", encrypted),
                    (key, "task:field", encrypted[:-3] + "AAA"),
                ):
                    with self.assertRaises(TransformError):
                        decrypt_authenticated(ciphertext, wrong_key, algorithm, binding)

    def test_salted_hash_and_mask(self):
        first = salted_sha256("13800138000")
        second = salted_sha256("13800138000")
        self.assertNotEqual(first, second)
        self.assertEqual(len(first.split(":")[1]), 32)
        self.assertEqual(len(first.split(":")[2]), 64)
        self.assertEqual(mask_value("13800138000", 3, 4), "138****8000")
        self.assertEqual(mask_value("短", 3, 4), "*")
        with self.assertRaises(TransformError):
            mask_value("abc", 0, 0, "**")


if __name__ == "__main__":
    unittest.main()
