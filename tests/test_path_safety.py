import asyncio
import unittest
from pathlib import Path

from backend.config import WORKSPACE_DIR
from backend.hitl_bridge import HITL_BRIDGE
from backend.tools import _is_protected_path, _is_within_workspace, exec_manage_files_folders


class PathSafetyTests(unittest.TestCase):
    def test_system_tree_is_protected_but_workspace_is_not(self):
        self.assertTrue(_is_protected_path(Path(r"C:\Windows\System32\drivers")))
        self.assertTrue(_is_protected_path(Path(r"C:\Program Files\Example")))
        self.assertFalse(_is_protected_path(WORKSPACE_DIR / "example.txt"))

    def test_workspace_boundary(self):
        self.assertTrue(_is_within_workspace(WORKSPACE_DIR / "example.txt"))
        self.assertFalse(_is_within_workspace(WORKSPACE_DIR.parent / "outside.txt"))

    def test_delete_outside_workspace_requires_approval(self):
        old_handler = HITL_BRIDGE._action_approval_handler
        try:
            HITL_BRIDGE.register_handlers(None, None, None)
            result = asyncio.run(exec_manage_files_folders("delete", str(WORKSPACE_DIR.parent / "not-created.tmp")))
            self.assertFalse(result["ok"])
            self.assertIn("aprobación", result["error"])
        finally:
            HITL_BRIDGE.register_handlers(None, None, old_handler)


if __name__ == "__main__":
    unittest.main()
