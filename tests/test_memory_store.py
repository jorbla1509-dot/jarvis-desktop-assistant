import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import memory_store


class MemoryStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(dir=memory_store.BASE_DIR / "tmp")
        self.db_patch = patch.object(memory_store, "DB_PATH", Path(self.temp_dir.name) / "test.sqlite3")
        self.db_patch.start()

    def tearDown(self):
        self.db_patch.stop()
        self.temp_dir.cleanup()

    def test_save_search_update_and_forget(self):
        saved = memory_store.remember_user_fact("Prefiere respuestas breves", "preference")
        self.assertTrue(saved["ok"])
        self.assertEqual(memory_store.search_user_memory("respuestas breves")["count"], 1)
        updated = memory_store.remember_user_fact("Prefiere respuestas breves", "project")
        self.assertTrue(updated["updated"])
        self.assertEqual(memory_store.search_user_memory("respuestas breves", "project")["count"], 1)
        self.assertTrue(memory_store.forget_user_memory(saved["id"])["deleted"])
        self.assertEqual(memory_store.search_user_memory("respuestas breves")["count"], 0)

    def test_rejects_obvious_credentials(self):
        self.assertFalse(memory_store.remember_user_fact("contraseña es abc123")["ok"])
        self.assertFalse(memory_store.remember_user_fact("GROQ_API" + "_KEY=secret-value")["ok"])


if __name__ == "__main__":
    unittest.main()
