"""Extract and classify testing-related skills from a SQLite dataset."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import tempfile
import time
from pathlib import Path

from gitskills.domain.testing.filtering import load_testing_terms, match_testing_groups

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DB = ROOT / "data" / "blockchain_skills.db"
DEFAULT_TERMS = ROOT / "config" / "testing_terms.json"
DEFAULT_OUTPUT = ROOT / "data" / "testing_skills.db"
DEFAULT_BATCH_SIZE = 500
MATCHES_TABLE_SQL = """\
CREATE TABLE testing_filter_matches (
    repo_full_name TEXT NOT NULL,
    path TEXT NOT NULL,
    group_id TEXT NOT NULL,
    category TEXT NOT NULL,
    matched_patterns TEXT NOT NULL,
    PRIMARY KEY (repo_full_name, path, group_id),
    FOREIGN KEY (repo_full_name, path) REFERENCES artifacts (repo_full_name, path)
)
"""


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--db", type=Path, default=DEFAULT_DB,
                        help=f"banco de entrada (padrão: {DEFAULT_DB})")
    parser.add_argument("--terms", type=Path, default=DEFAULT_TERMS,
                        help=f"JSON de termos (padrão: {DEFAULT_TERMS})")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT,
                        help=f"banco de saída (padrão: {DEFAULT_OUTPUT})")
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE,
                        help=f"registros lidos por lote (padrão: {DEFAULT_BATCH_SIZE})")
    parser.add_argument("--overwrite", action="store_true",
                        help="substitui o banco de saída se ele já existir")


def _readonly_connection(path: Path) -> sqlite3.Connection:
    uri = path.resolve().as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    connection.execute("PRAGMA query_only = ON")
    return connection


def _artifact_schema(connection: sqlite3.Connection) -> str:
    row = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'artifacts'"
    ).fetchone()
    if row is None or not row[0]:
        raise ValueError("O banco de entrada não contém uma tabela 'artifacts' com schema copiável.")
    return row[0]


def _text_value(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return str(value)


def _quote_identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _print_progress(scanned: int, total: int, selected: int, started_at: float) -> None:
    elapsed = time.perf_counter() - started_at
    percentage = scanned / total * 100 if total else 100.0
    rate = scanned / elapsed if elapsed > 0 else 0.0
    remaining = max(total - scanned, 0)
    eta = remaining / rate if rate > 0 else 0.0
    print(
        f"Progresso: {scanned:,}/{total:,} ({percentage:.1f}%) | "
        f"selecionadas: {selected:,} | decorrido: {elapsed:.1f}s | restante: ~{eta:.1f}s",
        flush=True,
    )


def run(args: argparse.Namespace) -> int:
    started_at = time.perf_counter()
    if args.batch_size < 1:
        raise ValueError("--batch-size deve ser maior que zero.")
    if not args.db.is_file():
        raise FileNotFoundError(f"Banco de entrada não encontrado: {args.db}")
    if args.output.resolve() == args.db.resolve():
        raise ValueError("O banco de saída precisa ser diferente do banco de entrada.")
    if args.output.exists() and not args.overwrite:
        raise FileExistsError(f"O banco de saída já existe: {args.output} (use --overwrite para substituí-lo).")

    terms = load_testing_terms(args.terms)
    args.output.parent.mkdir(parents=True, exist_ok=True)

    temp_fd, temp_name = tempfile.mkstemp(
        prefix=f".{args.output.name}.", suffix=".tmp", dir=args.output.parent
    )
    os.close(temp_fd)
    temp_output = Path(temp_name)
    source: sqlite3.Connection | None = None
    target: sqlite3.Connection | None = None

    try:
        source = _readonly_connection(args.db)
        source_columns = [row[1] for row in source.execute("PRAGMA table_info(artifacts)")]
        required = {"repo_full_name", "path", "name", "description", "content", "dedup_primary"}
        missing = sorted(required - set(source_columns))
        if missing:
            raise ValueError(f"Tabela 'artifacts' sem colunas necessárias: {', '.join(missing)}")

        total = source.execute(
            "SELECT COUNT(*) FROM artifacts WHERE dedup_primary = 1"
        ).fetchone()[0]
        print(f"Iniciando extração: {total:,} registros para analisar.", flush=True)

        target = sqlite3.connect(temp_output)
        target.execute("PRAGMA foreign_keys = ON")
        target.execute(_artifact_schema(source))
        target.execute(MATCHES_TABLE_SQL)

        quoted_columns = ", ".join(_quote_identifier(name) for name in source_columns)
        placeholders = ", ".join("?" for _ in source_columns)
        insert_artifact = f"INSERT INTO artifacts ({quoted_columns}) VALUES ({placeholders})"
        insert_match = """\
            INSERT INTO testing_filter_matches
                (repo_full_name, path, group_id, category, matched_patterns)
            VALUES (?, ?, ?, ?, ?)
        """
        cursor = source.execute("SELECT * FROM artifacts WHERE dedup_primary = 1")
        scanned = selected = 0
        while rows := cursor.fetchmany(args.batch_size):
            artifact_batch: list[tuple[object, ...]] = []
            match_batch: list[tuple[str, str, str, str, str]] = []
            for row in rows:
                scanned += 1
                record = dict(zip(source_columns, row))
                text = "\n".join(
                    _text_value(record[field]) for field in ("name", "description", "content")
                )
                matches = match_testing_groups(text, terms)
                if not matches:
                    continue

                artifact_batch.append(row)
                repo_full_name = _text_value(record["repo_full_name"])
                path = _text_value(record["path"])
                match_batch.extend(
                    (
                        repo_full_name,
                        path,
                        match.group_id,
                        match.category,
                        json.dumps(match.patterns, ensure_ascii=False),
                    )
                    for match in matches
                )

            target.executemany(insert_artifact, artifact_batch)
            target.executemany(insert_match, match_batch)
            target.commit()
            selected += len(artifact_batch)
            _print_progress(scanned, total, selected, started_at)
        if total == 0:
            _print_progress(scanned, total, selected, started_at)

        target.close()
        target = None
        source.close()
        source = None
        if args.output.exists() and not args.overwrite:
            raise FileExistsError(f"O banco de saída já existe: {args.output} (use --overwrite para substituí-lo).")
        os.replace(temp_output, args.output)
    except Exception:
        if target is not None:
            target.close()
        if source is not None:
            source.close()
        temp_output.unlink(missing_ok=True)
        raise

    elapsed_seconds = time.perf_counter() - started_at
    print(f"Registros analisados: {scanned:,}")
    print(f"Skills selecionadas: {selected:,}")
    print(f"Banco de saída: {args.output}")
    print(f"Tempo de execução: {elapsed_seconds:.2f} s")
    return 0
