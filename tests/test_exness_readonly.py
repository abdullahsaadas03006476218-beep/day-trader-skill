import base64
import json
import unittest
import io
import urllib.error
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from railway_app.exness_readonly import (
    ExnessReadOnlyClient,
    load_signing_key,
    signed_get_headers,
    validate_account_id,
    validate_base_url,
)


class ExnessReadOnlyTests(unittest.TestCase):
    def setUp(self):
        self.key = Ed25519PrivateKey.generate()
        raw = self.key.private_bytes(
            serialization.Encoding.Raw,
            serialization.PrivateFormat.Raw,
            serialization.NoEncryption(),
        )
        self.private_text = (raw + self.key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )).hex()

    def test_load_generated_128_hex_ed25519_key(self):
        loaded = load_signing_key(self.private_text)
        self.assertIsInstance(loaded, Ed25519PrivateKey)

    def test_rejects_mismatched_public_half(self):
        corrupted = self.private_text[:-2] + ("00" if self.private_text[-2:] != "00" else "01")
        with self.assertRaisesRegex(ValueError, "public half"):
            load_signing_key(corrupted)

    def test_signed_get_headers_match_exact_path_and_verify(self):
        path = "/v1/trading/access-point?account_id=16000875143"
        headers = signed_get_headers("exnsk-test-public-id", self.key, path, 123456789)
        payload = base64.urlsafe_b64decode(headers["EXN-DATA"] + "==")
        data = json.loads(payload)
        self.assertEqual(data["path"], path)
        self.assertEqual(data["method"], "GET")
        self.assertEqual(data["idempotency_key"], "")
        self.assertEqual(headers["EXN-IDEMPOTENCY-KEY"], "")
        signature = base64.urlsafe_b64decode(headers["EXN-SIGN"] + "==")
        self.key.public_key().verify(signature, payload)

    def test_account_id_is_positive_uint64(self):
        self.assertEqual(validate_account_id("16000875143"), "16000875143")
        for value in ("0", "-1", "1.5", str(2**64)):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_account_id(value)

    def test_gateway_requires_https_origin_only(self):
        self.assertEqual(validate_base_url("https://api.exness-api.com"), "https://api.exness-api.com")
        for value in ("http://example.com", "https://user:pass@example.com",
                      "https://example.com/path", "https://example.com?x=1"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_base_url(value)

    def test_http_error_exposes_only_numeric_exness_code(self):
        client = ExnessReadOnlyClient(
            "public-id", self.private_text, "16000875143",
            "https://api.exness-api.com",
        )
        body = json.dumps({
            "code": 1001,
            "message": "sensitive upstream detail must not be echoed",
        }).encode()
        error = urllib.error.HTTPError(
            "https://api.exness-api.com/test", 401, "Unauthorized", {}, io.BytesIO(body)
        )
        with patch.object(client._opener, "open", side_effect=error):
            with self.assertRaises(Exception) as caught:
                client._get_json("https://api.exness-api.com", "/test")
        self.assertEqual(getattr(caught.exception, "http_status", None), 401)
        self.assertEqual(getattr(caught.exception, "exness_error_code", None), 1001)
        self.assertNotIn("sensitive upstream detail", str(caught.exception))

    def test_http_error_without_valid_code_stays_sanitized(self):
        client = ExnessReadOnlyClient(
            "public-id", self.private_text, "16000875143",
            "https://api.exness-api.com",
        )
        body = json.dumps({"code": "not-a-number", "message": "do not echo"}).encode()
        error = urllib.error.HTTPError(
            "https://api.exness-api.com/test", 401, "Unauthorized", {}, io.BytesIO(body)
        )
        with patch.object(client._opener, "open", side_effect=error):
            with self.assertRaises(Exception) as caught:
                client._get_json("https://api.exness-api.com", "/test")
        self.assertIsNone(getattr(caught.exception, "exness_error_code", None))
        self.assertNotIn("do not echo", str(caught.exception))

    def test_no_order_methods_are_exposed(self):
        self.assertFalse(hasattr(ExnessReadOnlyClient, "place_order"))
        self.assertFalse(hasattr(ExnessReadOnlyClient, "modify_order"))
        self.assertFalse(hasattr(ExnessReadOnlyClient, "close_position"))


if __name__ == "__main__":
    unittest.main()
