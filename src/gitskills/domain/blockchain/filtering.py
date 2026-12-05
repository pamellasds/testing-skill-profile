"""Shared term matching helpers for dataset filters."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Pattern


@dataclass(frozen=True)
class DomainTerms:
    strong: tuple[tuple[str, Pattern[str]], ...]
    weak: tuple[tuple[str, Pattern[str]], ...]


def load_domain_terms(path: Path) -> DomainTerms:
    """Load and validate strong and weak regex terms from the domain config."""
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Não foi possível ler a configuração de termos {path}: {exc}") from exc

    if not isinstance(config, dict):
        raise ValueError("A configuração deve ser um objeto JSON com as listas 'fortes' e 'fracos'.")

    groups: dict[str, tuple[tuple[str, Pattern[str]], ...]] = {}
    for config_key, group_name in (("fortes", "fortes"), ("fracos", "fracos")):
        terms = config.get(config_key)
        if not isinstance(terms, list) or not all(isinstance(term, str) and term for term in terms):
            raise ValueError(f"A chave '{config_key}' deve conter uma lista de regexes não vazias.")
        compiled: list[tuple[str, Pattern[str]]] = []
        seen: set[str] = set()
        for term in terms:
            if term in seen:
                continue
            seen.add(term)
            try:
                compiled.append((term, re.compile(term, re.IGNORECASE)))
            except re.error as exc:
                raise ValueError(f"Regex inválida em '{config_key}': {term!r}: {exc}") from exc
        groups[group_name] = tuple(compiled)

    return DomainTerms(strong=groups["fortes"], weak=groups["fracos"])


def _is_ascii_alphanumeric(char: str) -> bool:
    return char.isascii() and char.isalnum()


def matching_terms(compiled_terms: tuple[tuple[str, Pattern[str]], ...], text: str) -> list[str]:
    """Return distinct matching terms with ASCII alphanumeric boundaries."""
    matched: list[str] = []
    for term, regex in compiled_terms:
        for match in regex.finditer(text):
            start, end = match.span()
            left_boundary = start == 0 or not _is_ascii_alphanumeric(text[start - 1])
            right_boundary = end == len(text) or not _is_ascii_alphanumeric(text[end])
            if left_boundary and right_boundary:
                matched.append(term)
                break
    return matched


def match_domain(text: str, terms: DomainTerms) -> tuple[list[str], list[str]] | None:
    """Apply the domain rule: at least one strong term or two distinct weak terms."""
    strong_hits = matching_terms(terms.strong, text)
    weak_hits = matching_terms(terms.weak, text)
    if strong_hits or len(weak_hits) >= 2:
        return strong_hits, weak_hits
    return None
