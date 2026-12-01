"""Selected files remain readable on the next turn without putting original bytes in SSE snapshots."""
import base64
from io import BytesIO
import unittest
from uuid import uuid4
from zipfile import ZipFile

from PIL import Image
from pypdf import PdfWriter

import attachments
import storage


def upload(name, data, **extra):
    return {"name": name, "data": base64.b64encode(data).decode("ascii"), **extra}


class AttachmentTests(unittest.TestCase):
    def test_text_and_image_preserve_order_and_hide_payloads_from_live_view(self):
        image = BytesIO()
        Image.new("RGB",(20,20),"red").save(image,"PNG")
        entries = attachments.validate_attachments([upload("note.md", b"Table by the door.", text="ignored"),
                                                    upload("photo.png", image.getvalue())])
        msg = {"speaker":"me", "text":"Use these", "message_id":uuid4().hex,
               "timestamp":storage.now(), "attachments":entries}
        self.assertIn("Table by the door.", storage.transcript([msg]))
        self.assertNotIn("ignored", storage.transcript([msg]))
        images = attachments.images_for([msg])
        self.assertEqual([(f["name"], f["message_time"]) for f in images], [("photo.png", msg["timestamp"])])
        public = storage.view(storage.new_chat(messages=[msg]))
        self.assertEqual([f["name"] for f in public["messages"][0]["attachments"]], ["note.md", "photo.png"])
        self.assertNotIn("data", public["messages"][0]["attachments"][1])
        self.assertIn("data", msg["attachments"][1])

    def test_docx_content_and_scanned_pdf_guidance(self):
        contents = BytesIO()
        with ZipFile(contents, "w") as doc:
            doc.writestr("word/document.xml", '<w:document xmlns:w="urn:word"><w:p><w:r><w:t>Hello</w:t></w:r></w:p></w:document>')
        self.assertEqual(attachments.validate_attachments([upload("draft.docx", contents.getvalue())])[0]["text"], "Hello")
        pdf = PdfWriter()
        pdf.add_blank_page(width=20,height=20)
        stream = BytesIO()
        pdf.write(stream)
        with self.assertRaisesRegex(ValueError, "text layer"):
            attachments.validate_attachments([upload("scan.pdf",stream.getvalue())])

    def test_invalid_files_fail_without_accepting_part_of_a_message(self):
        for bad in [upload("../escape.txt",b"x"), upload("image.png",b"hello"),
                    upload("binary", b"\x00\xff"), {"name":"name.txt","data":"*"}]:
            with self.subTest(file=bad["name"]), self.assertRaises(ValueError):
                attachments.validate_attachments([upload("good.txt",b"sample"), bad])
        with self.assertRaisesRegex(ValueError, "six"):
            attachments.validate_attachments([upload("notes",b"a")] * 7)
