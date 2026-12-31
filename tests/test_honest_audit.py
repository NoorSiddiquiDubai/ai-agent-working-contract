import io
import json
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout

from tools.honest_audit import main, scan_repository


class TestHonestAuditCLI(unittest.TestCase):
    def test_clean_repository_passes_with_zero_findings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "app.py").write_text(
                "from fastapi import FastAPI, Depends\n"
                "app = FastAPI()\n"
                "def verify(): return True\n"
                "@app.post('/items', dependencies=[Depends(verify)])\n"
                "def create_item():\n"
                "    return {'ok': True}\n",
                encoding="utf-8",
            )
            findings = scan_repository(root)
            self.assertEqual(findings, [])
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = main([str(root), "--fail-on", "warning"])
            self.assertEqual(rc, 0)
            self.assertIn("PASS: 0 findings.", buf.getvalue())

    def test_detects_fake_status_localstorage_demo_creds_secret_and_unprotected_route(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bad_api.py").write_text(
                "from fastapi import FastAPI\n"
                "app = FastAPI()\n"
                "API_KEY = 'sk-abcdefghijklmnopqrstuvwxyz123456'\n"
                "@app.post('/publish')\n"
                "def publish():\n"
                "    return {'status': 'OPERATIONAL', 'note': '100% operational'}\n",
                encoding="utf-8",
            )
            (root / "bad_ui.js").write_text(
                "localStorage.setItem('auth_token', 'xyz');\n"
                "if (password === 'admin') { unlock(); }\n",
                encoding="utf-8",
            )

            findings = scan_repository(root)
            rule_ids = {f.rule_id for f in findings}
            self.assertIn("FAKE-STATUS-001", rule_ids)
            self.assertIn("BANNED-CLAIM-002", rule_ids)
            self.assertIn("CLIENT-AUTH-003", rule_ids)
            self.assertIn("DEMO-CREDS-004", rule_ids)
            self.assertIn("SECRET-LEAK-005", rule_ids)
            self.assertIn("UNPROTECTED-API-006", rule_ids)

            # Secret snippet must always be redacted
            secret_finding = [f for f in findings if f.rule_id == "SECRET-LEAK-005"][0]
            self.assertEqual(secret_finding.snippet, "[REDACTED POTENTIAL SECRET]")

            # JSON CLI exits 1 on critical
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = main([str(root), "--format", "json", "--fail-on", "critical"])
            self.assertEqual(rc, 1)
            report = json.loads(buf.getvalue())
            self.assertGreaterEqual(report["critical"], 4)

    def test_markdown_report_and_init_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out_file = root / "STATUS.md"

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc_init = main([str(root), "--init"])
            self.assertEqual(rc_init, 0)
            self.assertTrue((root / "AGENTS.md").exists())

            rc_md = main([str(root), "--format", "markdown", "--output", str(out_file)])
            self.assertEqual(rc_md, 0)
            content = out_file.read_text(encoding="utf-8")
            self.assertIn("# Honest Audit Report", content)
            self.assertIn("PASS: 0 findings", content)


if __name__ == "__main__":
    unittest.main()
