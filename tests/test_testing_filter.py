from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from gitskills import main


class ExtractTestingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.db_path = self.root / "source.db"
        self.terms_path = self.root / "terms.json"
        self.output_path = self.root / "result.db"
        self.terms_path.write_text(json.dumps({
            "version": "test",
            "flags": ["IGNORECASE", "MULTILINE"],
            "groups": [
                {
                    "id": "R01",
                    "category": "UNIT",
                    "patterns": [
                        r"\bunit[-_\s]*(?:tests?|testing)\b",
                        r"\bunit[-_\s]+testing\b",
                    ],
                },
                {
                    "id": "R02",
                    "category": "INTEGRATION",
                    "patterns": [r"\bintegration[-_\s]*(?:tests?|testing)\b"],
                },
                {"id": "R07", "category": "APPROACH", "patterns": [r"\btdd\b"]},
                {"id": "R12", "category": "RUNNER", "patterns": [r"\bpytest\b"]},
                {
                    "id": "R17",
                    "category": "TEST_FILES",
                    "patterns": [r"(?m)^\s*Scenario:\s+"],
                },
            ],
        }), encoding="utf-8")
        self._create_source_db()

    def _create_source_db(self) -> None:
        connection = sqlite3.connect(self.db_path)
        connection.execute("""\
            CREATE TABLE artifacts (
                repo_full_name TEXT NOT NULL,
                path TEXT NOT NULL,
                file_sha TEXT,
                name TEXT,
                description TEXT,
                content TEXT,
                dedup_primary INTEGER,
                PRIMARY KEY (repo_full_name, path)
            )
        """)
        connection.executemany(
            "INSERT INTO artifacts VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                ("org/name", "name.md", "sha-name", "UNIT-test and unit testing", None, None, 1),
                ("org/description", "description.md", "sha-desc", None, "Integration testing setup", None, 1),
                (
                    "org/content",
                    "content.md",
                    "sha-content",
                    None,
                    None,
                    "This skill documents\nTDD for pytest.\nScenario: successful execution",
                    1,
                ),
                ("org/none", "none.md", "sha-none", "Blockchain deployment guide", None, None, 1),
                ("org/non-primary", "copy.md", "sha-copy", "unit-test helper", None, None, 0),
            ],
        )
        connection.commit()
        connection.close()

    def _run_command(self, *extra_args: str) -> int:
        return main([
            "extract-testing",
            "--db", str(self.db_path),
            "--terms", str(self.terms_path),
            "--output", str(self.output_path),
            *extra_args,
        ])

    def test_cli_selects_matching_rows_and_records_all_category_evidence(self) -> None:
        output_text = StringIO()
        with redirect_stdout(output_text):
            result = self._run_command("--batch-size", "2")

        self.assertEqual(result, 0)
        output = sqlite3.connect(self.output_path)
        try:
            rows = output.execute(
                "SELECT repo_full_name, path FROM artifacts ORDER BY path"
            ).fetchall()
            self.assertEqual(rows, [
                ("org/content", "content.md"),
                ("org/description", "description.md"),
                ("org/name", "name.md"),
            ])

            name_matches = output.execute(
                """\
                SELECT group_id, category, matched_patterns
                FROM testing_filter_matches WHERE path = 'name.md'
                """
            ).fetchall()
            self.assertEqual(len(name_matches), 1)
            self.assertEqual(name_matches[0][:2], ("R01", "UNIT"))
            self.assertEqual(json.loads(name_matches[0][2]), [
                r"\bunit[-_\s]*(?:tests?|testing)\b",
                r"\bunit[-_\s]+testing\b",
            ])

            content_matches = output.execute(
                """\
                SELECT group_id, category, matched_patterns
                FROM testing_filter_matches WHERE path = 'content.md' ORDER BY group_id
                """
            ).fetchall()
            self.assertEqual(
                [(group_id, category) for group_id, category, _ in content_matches],
                [("R07", "APPROACH"), ("R12", "RUNNER"), ("R17", "TEST_FILES")],
            )
            self.assertEqual(
                json.loads(content_matches[2][2]), [r"(?m)^\s*Scenario:\s+"]
            )
            self.assertEqual(
                output.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0], 3
            )
            self.assertEqual(output.execute("PRAGMA table_info(artifacts)").fetchall()[2][1], "file_sha")
        finally:
            output.close()

        source = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(source.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0], 5)
        finally:
            source.close()

        progress = output_text.getvalue()
        self.assertIn("Iniciando extração: 4 registros", progress)
        self.assertIn("Progresso: 4/4 (100.0%)", progress)
        self.assertIn("selecionadas: 3", progress)
        self.assertIn("Skills selecionadas: 3", progress)

    def test_existing_output_is_not_overwritten_without_flag(self) -> None:
        self.output_path.write_bytes(b"keep")
        with self.assertRaises(FileExistsError):
            self._run_command()
        self.assertEqual(self.output_path.read_bytes(), b"keep")

    def test_invalid_regex_is_reported_without_creating_output(self) -> None:
        config = json.loads(self.terms_path.read_text(encoding="utf-8"))
        config["groups"][0]["patterns"] = ["("]
        self.terms_path.write_text(json.dumps(config), encoding="utf-8")

        with self.assertRaisesRegex(ValueError, "Regex inválida no grupo 'R01'"):
            self._run_command()
        self.assertFalse(self.output_path.exists())


if __name__ == "__main__":
    unittest.main()
