"""Reviewed profile imports share the existing atomic memory store and character budget."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi import HTTPException
import shared_memory as memory
import storage


class ProfileTests(unittest.TestCase):
    def setUp(self):
        library = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(storage, "CHAT_DIR", library))

    def save_notes(self, text):
        return memory.save_global(text, memory.private_store.snapshot(memory.global_note())["revision"])

    def save_fact(self, fact, **changes):
        args = {"revision": memory.import_details()["revision"],
                "groups": [{"heading": "How I work", "facts": [fact]}]}
        return memory.import_profile(memory.ProfileImport(**(args | changes)))

    def test_replace_only_the_reviewed_import(self):
        handwritten = "## About me\n\nA handwritten detail.\n"
        self.save_notes(handwritten)
        first = self.save_fact("Use figures.")
        tail = "\n\n## Projects\n\nA handwritten note below the import.\n"
        self.save_notes(first["value"] + tail)
        with self.assertRaisesRegex(HTTPException, "Confirm replacement"):
            self.save_fact("Use drawings.")
        self.assertEqual(memory.global_note(), first["value"] + tail)
        updated = self.save_fact("Use drawings.", replace=True)["value"]
        self.assertEqual(updated, (first["value"] + tail).replace("Use figures.", "Use drawings."))
        self.assertTrue(updated.startswith(handwritten))
        frame = memory.context({"id":"a"*32})
        self.assertIn("Use drawings.", frame)
        self.assertNotIn(memory.IMPORT_START, frame)

    def test_limit_includes_surrounding_notes_and_unicode(self):
        self.save_notes("Manual note.")
        first = self.save_fact("🙂")["value"]
        padding = "🙂" * (memory.MEMORY_LIMIT - len(first) + 1)
        exact = self.save_fact(padding, replace=True)["value"]
        self.assertEqual(len(exact), 4000)
        with self.assertRaisesRegex(HTTPException, "Trim 1 characters"):
            self.save_fact(padding + "x", replace=True)
        self.assertEqual(memory.global_note(), exact)

    def test_stale_review_empty_and_multiline_values_do_not_write(self):
        revision = memory.import_details()["revision"]
        self.save_notes("Updated in another window")
        for fact, args in [("draft", {"revision":revision}), ("  ", {}), ("a\n## fake heading", {})]:
            with self.subTest(fact=fact), self.assertRaises(HTTPException):
                self.save_fact(fact, **args)
            self.assertEqual(memory.global_note(), "Updated in another window")

    def test_edited_marker_pair_is_never_replaced_silently(self):
        self.save_notes("My notes\n" + memory.IMPORT_START + "\nHandwritten text")
        with self.assertRaisesRegex(HTTPException, "import markers"):
            memory.import_details()
        self.assertTrue(memory.global_note().endswith("Handwritten text"))
