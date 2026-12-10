import unittest

from unittest.mock import patch

from backend.config import HOST, PORT, _get_local_host
from backend.server import _origin_allowed


class ServerOriginTests(unittest.TestCase):
    def test_local_origin_is_allowed(self):
        self.assertTrue(_origin_allowed(f"http://{HOST}:{PORT}"))

    def test_non_loopback_bind_is_rejected(self):
        with patch.dict("os.environ", {"JARVIS_HOST": "0.0.0.0"}):
            with self.assertRaises(ValueError):
                _get_local_host()

    def test_foreign_origin_is_rejected(self):
        self.assertFalse(_origin_allowed("http://evil.example"))
        self.assertFalse(_origin_allowed(None))
        self.assertFalse(_origin_allowed("http://127.0.0.1:9999"))


if __name__ == "__main__":
    unittest.main()
