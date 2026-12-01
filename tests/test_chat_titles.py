import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import chat_titles
import storage


class ChatTitleTests(unittest.TestCase):
    def test_first_meaningful_line_is_plain_text(self):
        body = ("## **Summary from the previous chat**\n---\n"
                "> - **Compare** [library hours](https://example.org/hours) in `June`. More.")
        self.assertEqual(chat_titles.from_message(body), "Compare library hours in June.")
        self.assertEqual(chat_titles.from_message("Here’s a concise summary of our conversation so far:\n## _Bus lanes_"), "Bus lanes")
        self.assertEqual(chat_titles.from_message("**TL;DR:** A four-day week"), "A four-day week")
        self.assertEqual(chat_titles.from_message("## C# and snake_case"), "C# and snake_case")

    def test_existing_titles_work_immediately_without_rewriting_history_on_read(self):
        library = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(storage, "CHAT_DIR", library))
        chat = storage.new_chat()
        chat.update(title="**Summary from the previous chat** (continued)",
                    messages=[{"speaker":"claude", "text":"## Summary from the previous chat\n- A summary."},
                              {"speaker":"me", "text":"## Should we buy the [prototype](https://example.org)?"}])
        path = library / (chat["id"] + ".json")
        path.write_text(json.dumps(chat), encoding="utf-8")  # Older file created before normalization.
        before = path.read_bytes()
        self.assertEqual(storage.list_chats()[0]["title"], "Should we buy the prototype? (continued)")
        saved = storage.read(chat["id"])
        self.assertEqual(saved["title"], storage.list_chats()[0]["title"])
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(saved["messages"], chat["messages"])
        storage.save(saved)
        self.assertEqual(json.loads(path.read_bytes())["title"], saved["title"])

    def test_renamed_chats_keep_their_chosen_subject(self):
        chat = {"title":"**Summary:** Project Delta", "renamed":True, "messages":[]}
        self.assertEqual(chat_titles.for_chat(chat), "Summary: Project Delta")
        self.assertEqual(chat_titles.for_chat({"title":"# Title:", "messages":[]}), "New chat")
