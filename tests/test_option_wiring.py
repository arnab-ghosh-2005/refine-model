"""API option wiring: contextual_style and short_expand are accepted through ALLOWED_OPTIONS and reach Config.
Option validation runs before any job is queued, so these tests send requests that fail or pass validation
without running the refinery."""
import io, json, os, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from docx import Document  # noqa: E402
from app import main  # noqa: E402
from engine.refine_engine import Config  # noqa: E402


def _docx_bytes():
    d = Document()
    d.add_paragraph("A short test paragraph for option validation only.")
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


class OptionAllowListTests(unittest.TestCase):
    def test_contextual_style_is_allowed(self):
        self.assertIn("contextual_style", main.ALLOWED_OPTIONS)

    def test_short_expand_is_allowed(self):
        self.assertIn("short_expand", main.ALLOWED_OPTIONS)

    def test_config_accepts_both_fields(self):
        cfg = Config(contextual_style=True, short_expand=True)
        self.assertTrue(cfg.contextual_style)
        self.assertTrue(cfg.short_expand)

    def test_defaults_are_off(self):
        cfg = Config()
        self.assertFalse(cfg.contextual_style)
        self.assertFalse(cfg.short_expand)

    def test_ui_does_not_default_to_a_3000_word_assignment(self):
        index_path = os.path.join(
            os.path.dirname(__file__), "..", "app", "static", "index.html")
        with open(index_path, encoding="utf-8") as f:
            html = f.read()
        self.assertIn('id="wordLimit" type="text" value=""', html)
        self.assertIn("if (Number.isFinite(wordLimit) && wordLimit > 0)", html)
        self.assertNotIn(
            'word_limit: parseInt($(\"wordLimit\").value, 10) || 3000',
            html,
        )


class OptionApiTests(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient
        self.client = TestClient(main.app, raise_server_exceptions=False)

    def _post(self, opts):
        return self.client.post(
            "/api/jobs",
            files={"file": ("in.docx", _docx_bytes(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
            data={"options": json.dumps(opts)},
        )

    def test_unknown_option_is_still_rejected(self):
        r = self._post({"not_a_real_option": True})
        self.assertEqual(r.status_code, 400)
        self.assertIn("unknown option", r.text)

    def test_contextual_style_boolean_is_not_rejected_as_unknown(self):
        r = self._post({"contextual_style": True})
        self.assertNotIn("unknown option", r.text)

    def test_short_expand_boolean_is_not_rejected_as_unknown(self):
        r = self._post({"short_expand": True})
        self.assertNotIn("unknown option", r.text)


if __name__ == "__main__":
    unittest.main()
