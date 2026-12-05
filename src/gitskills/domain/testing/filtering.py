"""Load and apply the grouped regex rules used to identify testing skills."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Pattern


@dataclass(frozen=True)
class TestingGroup:
    id: str
    category: str
    patterns: tuple[tuple[str, Pattern[str]], ...]


@dataclass(frozen=True)
class TestingTerms:
    groups: tuple[TestingGroup, ...]


@dataclass(frozen=True)
class TestingMatch:
    group_id: str
    category: str
    patterns: tuple[str, ...]


_SUPPORTED_FLAGS = {
    "IGNORECASE": re.IGNORECASE,
    "MULTILINE": re.MULTILINE,
}


def load_testing_terms(path: Path) -> TestingTerms:
    """Load and validate grouped patterns from the testing-terms JSON file."""
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Não foi possível ler a configuração de termos {path}: {exc}") from exc

    if not isinstance(config, dict):
        raise ValueError("A configuração de testes deve ser um objeto JSON.")

    flags = config.get("flags", [])
    if not isinstance(flags, list) or not all(isinstance(flag, str) for flag in flags):
        raise ValueError("A chave 'flags' deve conter uma lista de nomes de flags regex.")
    unknown_flags = sorted(set(flags) - _SUPPORTED_FLAGS.keys())
    if unknown_flags:
        raise ValueError(f"Flags regex não suportadas: {', '.join(unknown_flags)}")
    regex_flags = re.NOFLAG
    for flag in flags:
        regex_flags |= _SUPPORTED_FLAGS[flag]

    raw_groups = config.get("groups")
    if not isinstance(raw_groups, list) or not raw_groups:
        raise ValueError("A chave 'groups' deve conter uma lista não vazia de grupos.")

    groups: list[TestingGroup] = []
    seen_ids: set[str] = set()
    for index, raw_group in enumerate(raw_groups):
        if not isinstance(raw_group, dict):
            raise ValueError(f"O grupo de termos no índice {index} deve ser um objeto.")

        group_id = raw_group.get("id")
        category = raw_group.get("category")
        raw_patterns = raw_group.get("patterns")
        if not isinstance(group_id, str) or not group_id:
            raise ValueError(f"O grupo no índice {index} precisa ter um 'id' não vazio.")
        if group_id in seen_ids:
            raise ValueError(f"ID de grupo duplicado na configuração: {group_id!r}.")
        if not isinstance(category, str) or not category:
            raise ValueError(f"O grupo {group_id!r} precisa ter uma 'category' não vazia.")
        if not isinstance(raw_patterns, list) or not raw_patterns or not all(
            isinstance(pattern, str) and pattern for pattern in raw_patterns
        ):
            raise ValueError(f"O grupo {group_id!r} precisa ter uma lista não vazia de regexes.")

        compiled: list[tuple[str, Pattern[str]]] = []
        seen_patterns: set[str] = set()
        for pattern in raw_patterns:
            if pattern in seen_patterns:
                continue
            seen_patterns.add(pattern)
            try:
                compiled.append((pattern, re.compile(pattern, regex_flags)))
            except re.error as exc:
                raise ValueError(f"Regex inválida no grupo {group_id!r}: {pattern!r}: {exc}") from exc

        seen_ids.add(group_id)
        groups.append(TestingGroup(group_id, category, tuple(compiled)))

    return TestingTerms(tuple(groups))


def match_testing_groups(text: str, terms: TestingTerms) -> tuple[TestingMatch, ...]:
    """Return every group with at least one pattern matching the supplied text."""
    matches: list[TestingMatch] = []
    for group in terms.groups:
        matched_patterns = tuple(
            pattern for pattern, regex in group.patterns if regex.search(text) is not None
        )
        if matched_patterns:
            matches.append(TestingMatch(group.id, group.category, matched_patterns))
    return tuple(matches)
