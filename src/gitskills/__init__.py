"""Command line interface for GitSkills data processing."""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from gitskills.commands.extract_blockchain import add_arguments as add_extract_arguments
from gitskills.commands.extract_blockchain import run as run_extract_blockchain
from gitskills.commands.extract_testing import add_arguments as add_extract_testing_arguments
from gitskills.commands.extract_testing import run as run_extract_testing


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gitskills", description="Processamento do dataset GitSkills.")
    commands = parser.add_subparsers(dest="command", required=True)

    extract_parser = commands.add_parser(
        "extract-blockchain",
        help="extrai skills relacionadas a blockchain/Web3",
        description="Filtra skills usando config/termos_dominio.json.",
    )
    add_extract_arguments(extract_parser)

    testing_parser = commands.add_parser(
        "extract-testing",
        help="extrai e classifica skills relacionadas a testes",
        description="Filtra skills usando config/testing_terms.json.",
    )
    add_extract_testing_arguments(testing_parser)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "extract-blockchain":
        return run_extract_blockchain(args)
    if args.command == "extract-testing":
        return run_extract_testing(args)
    raise AssertionError(f"Comando não tratado: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
