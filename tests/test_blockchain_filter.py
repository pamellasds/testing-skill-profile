from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from gitskills import main


class ExtractBlockchainTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.db_path = self.root / "source.db"
        self.terms_path = self.root / "terms.json"
        self.output_path = self.root / "result.db"
        self.terms_path.write_text(json.dumps({
            "fortes": ["blockchain"],
            "fracos": ["wallet", "staking"],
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
                ("org/name", "name.md", "sha-name", "BlockChain guide", None, None, 1),
                ("org/description", "description.md", "sha-desc", None, "For blockchain apps", None, 1),
                ("org/content", "content.md", "sha-content", None, None, "Use BLOCKCHAIN networks", 1),
                ("org/weak-pair", "weak-pair.md", "sha-weak", "Wallet operations", "staking setup", None, 1),
                ("org/weak-single", "weak-single.md", "sha-single", "Wallet operations", None, None, 1),
                ("org/boundary", "boundary.md", "sha-boundary", "notblockchain guide", None, None, 1),
                ("org/non-primary", "copy.md", "sha-copy", "blockchain guide", None, None, 0),
            ],
        )
        connection.commit()
        connection.close()

    def test_cli_extracts_expected_rows_and_term_evidence(self) -> None:
        with redirect_stdout(StringIO()):
            result = main([
                "extract-blockchain",
                "--db", str(self.db_path),
                "--terms", str(self.terms_path),
                "--output", str(self.output_path),
                "--batch-size", "2",
            ])

        self.assertEqual(result, 0)
        output = sqlite3.connect(self.output_path)
        try:
            rows = output.execute("SELECT repo_full_name, path FROM artifacts ORDER BY path").fetchall()
            self.assertEqual(rows, [
                ("org/content", "content.md"),
                ("org/description", "description.md"),
                ("org/name", "name.md"),
                ("org/weak-pair", "weak-pair.md"),
            ])
            evidence = output.execute(
                "SELECT strong_terms, weak_terms FROM blockchain_filter_matches WHERE path = 'weak-pair.md'"
            ).fetchone()
            self.assertEqual(json.loads(evidence[0]), [])
            self.assertEqual(json.loads(evidence[1]), ["wallet", "staking"])
            self.assertEqual(output.execute("PRAGMA table_info(artifacts)").fetchall()[1][1], "path")
        finally:
            output.close()

        source = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(source.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0], 7)
        finally:
            source.close()

    def test_existing_output_is_not_overwritten_without_flag(self) -> None:
        self.output_path.write_bytes(b"keep")
        with self.assertRaises(FileExistsError):
            main([
                "extract-blockchain",
                "--db", str(self.db_path),
                "--terms", str(self.terms_path),
                "--output", str(self.output_path),
            ])
        self.assertEqual(self.output_path.read_bytes(), b"keep")


if __name__ == "__main__":
    unittest.main()
