import re
from typing import Any, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, model_validator


class LevelsResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # null somente quando status = ERROR/INCOMPLETE (G6: falha não vira rótulo negativo)
    unit: Optional[Literal["YES", "NO", "UNCERTAIN"]]
    integration: Optional[Literal["YES", "NO", "UNCERTAIN"]]
    e2e: Optional[Literal["YES", "NO", "UNCERTAIN"]]


class EvidenceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: Literal["PRESENCE", "UNIT", "INTEGRATION", "E2E"]
    rule: str = Field(..., min_length=1)
    basis: Literal["EXPLICIT", "BEHAVIORAL", "BOTH", "NONE"]
    quote: str = Field(..., min_length=1)
    reason: str = Field(..., min_length=1)


class SkillClassification(BaseModel):
    model_config = ConfigDict(extra="forbid")

    skill_id: str
    status: Literal["OK", "INCOMPLETE", "ERROR"]
    presence: Optional[Literal["A0", "A1", "A2", "A3"]]
    levels: LevelsResult
    non_dynamic: Optional[bool]
    evidence: list[EvidenceItem]
    review_required: bool

    @model_validator(mode="before")
    @classmethod
    def normalize_llm_quirks(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data

        # 1. Remove prefixos aninhados como "presence.A2" -> "A2"
        evidence = data.get("evidence")
        if isinstance(evidence, list):
            for item in evidence:
                if isinstance(item, dict) and isinstance(item.get("rule"), str):
                    item["rule"] = re.sub(
                        r"^(presence|unit|integration|e2e)\.",
                        "",
                        item["rule"],
                        flags=re.IGNORECASE,
                    )

        # 2. Se status == "OK" e presence é A0/A1/A2, preenche campos nulos com defaults negativos
        if data.get("status") == "OK":
            if data.get("non_dynamic") is None:
                data["non_dynamic"] = False

            levels = data.get("levels")
            if isinstance(levels, dict) and data.get("presence") in ("A0", "A1", "A2"):
                for k in ("unit", "integration", "e2e"):
                    if levels.get(k) is None:
                        levels[k] = "NO"

        return data


def _normalize_ws(text: str) -> str:
    """Colapsa espaços e quebras de linha múltiplos para comparação de citação."""
    return re.sub(r"\s+", " ", text).strip()


def validate_consistency(result: SkillClassification, skill_content: str) -> list[str]:
    """Verifica aderência às regras do prompt (retorna lista de violações encontradas)."""
    issues: list[str] = []
    normalized_content = skill_content.replace("\r\n", "\n")
    ws_content = _normalize_ws(normalized_content)

    # Regra G6 / Cenário D: ERROR/INCOMPLETE mantêm os campos classificatórios como null
    classificatory = [
        result.presence,
        result.non_dynamic,
        result.levels.unit,
        result.levels.integration,
        result.levels.e2e,
    ]
    if result.status != "OK":
        if any(v is not None for v in classificatory):
            issues.append(f"status='{result.status}' exige presence, levels e non_dynamic = null.")
    elif any(v is None for v in classificatory):
        issues.append("status='OK' exige presence, levels e non_dynamic preenchidos.")

    level_map = {
        "UNIT": result.levels.unit,
        "INTEGRATION": result.levels.integration,
        "E2E": result.levels.e2e,
    }
    yes_levels = [lvl for lvl, val in level_map.items() if val == "YES"]
    uncertain_levels = [lvl for lvl, val in level_map.items() if val == "UNCERTAIN"]

    # Regra TASK 5: A3 iff pelo menos um level é YES
    if yes_levels and result.presence != "A3":
        issues.append(f"Levels YES ({yes_levels}) exigem presence='A3', mas retornou '{result.presence}'.")
    if result.presence == "A3" and not yes_levels:
        issues.append("presence='A3' exige ao menos um level='YES'.")

    # Regra TASK 4: toda prescrição positiva e todo YES precisa de evidência
    evidence_labels = {ev.label for ev in result.evidence}
    if result.presence in ("A2", "A3") and "PRESENCE" not in evidence_labels:
        issues.append(f"presence='{result.presence}' exige ao menos uma evidência com label='PRESENCE'.")

    for lvl in yes_levels:
        if lvl not in evidence_labels:
            issues.append(f"Level {lvl}='YES' exige ao menos uma evidência com label='{lvl}'.")

    # Regra TASK 4: citação exata e contínua em skill_content (tolerando variação de espaços/quebras)
    for idx, ev in enumerate(result.evidence):
        normalized_quote = ev.quote.replace("\r\n", "\n")
        if normalized_quote not in normalized_content and _normalize_ws(normalized_quote) not in ws_content:
            issues.append(f"Evidência #{idx} ({ev.label}/{ev.rule}) possui quote não encontrada literalmente no texto.")

    # Regra TASK 5: review_required=true para UNCERTAIN ou análise incompleta
    if (uncertain_levels or result.status != "OK") and not result.review_required:
        issues.append("Incerteza (UNCERTAIN) ou status != OK exige review_required=true.")

    return issues