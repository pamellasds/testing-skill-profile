import argparse
import hashlib
import json
import math
import random
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import requests
from pydantic import ValidationError
from tqdm import tqdm

from schema import LevelsResult, SkillClassification, validate_consistency
from setup_llm import OLLAMA_HOST, ensure_model_ready

# Limites conservadores de contexto por modelo (tokens)
MODEL_MAX_CTX = {
    "qwen3:14b": 32768,
    "gpt-oss:20b": 65536,
}
DEFAULT_MAX_CTX = 32768
OUTPUT_TOKEN_RESERVE = 8192
SAFETY_MARGIN_TOKENS = 1024

COMPACT_CODEBOOK_RULES = """Authoritative Codebook Summary:
- Presence precedence: A3 > A2 > A1 > A0.
  - A0: No reference to dynamic software testing.
  - A1: Mentioned, described, or prohibited; no positive prescription.
  - A2: Positive dynamic testing prescription, no identifiable level (no YES).
  - A3: Positive dynamic testing prescription with at least one level = YES.
- Unit: U1 (explicit unit testing prescription) or U2 (behavioral: delimited unit + behavior verification + controlled dependencies).
- Integration: I1 (explicit integration testing prescription) or I2 (behavioral: identifiable components + actual interaction/interface contract + verification of interaction).
- E2E: E1 (explicit end-to-end testing prescription) or E2 (behavioral: external entry point + complete system flow + relevant boundaries + observable final result).
- General rules: G1 (tools/runners != level), G2 (prohibitions != positive; conditional positive counts), G3 (explicit vs behavioral contradiction -> UNCERTAIN), G4 (no automatic propagation E2E -> INTEGRATION/UNIT), G5 (static analysis/formal verification -> non_dynamic=true, not dynamic testing alone), G6 (incomplete/unreadable -> status=INCOMPLETE/ERROR, review_required=true), G7 (aggregate at skill level; multiple YES allowed)."""


def estimate_tokens(text: str) -> int:
    """Estimativa conservadora (~3 caracteres por token para inglês + código/markdown)."""
    return math.ceil(len(text) / 3.0)


def safe_filename(skill_id: str) -> str:
    """Garante nome de arquivo válido no Windows/Linux preservando unicidade."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", skill_id).strip(" .")
    if not cleaned:
        cleaned = "skill"
    if len(cleaned) > 120:
        digest = hashlib.sha1(skill_id.encode("utf-8")).hexdigest()[:10]
        cleaned = f"{cleaned[:100]}_{digest}"
    return cleaned


def extract_terms_from_json(obj: Any) -> list[str]:
    """Extrai recursivamente strings de termos de config/termos_teste.json."""
    terms: list[str] = []
    if isinstance(obj, str):
        if obj.strip():
            terms.append(obj.strip())
    elif isinstance(obj, list):
        for item in obj:
            terms.extend(extract_terms_from_json(item))
    elif isinstance(obj, dict):
        for val in obj.values():
            terms.extend(extract_terms_from_json(val))
    return sorted(set(terms), key=len, reverse=True)


def load_regex_terms(terms_path: Path) -> list[str]:
    """Lê config/termos_teste.json de forma tolerante a dados extras no fim do arquivo."""
    if not terms_path.exists():
        return [
            "unit test", "integration test", "e2e", "end-to-end",
            "forge test", "hardhat test", "pytest", "jest", "playwright",
            "cypress", "fuzz", "invariant", "slither", "echidna", "halmos",
            "assert", "mock", "stub", "test",
        ]

    raw_text = terms_path.read_text(encoding="utf-8-sig")
    decoder = json.JSONDecoder()
    terms: list[str] = []
    idx = 0
    length = len(raw_text)

    while idx < length:
        while idx < length and raw_text[idx].isspace():
            idx += 1
        if idx >= length:
            break
        try:
            obj, next_idx = decoder.raw_decode(raw_text, idx)
            terms.extend(extract_terms_from_json(obj))
            idx = next_idx
        except json.JSONDecodeError as exc:
            print(f"[aviso] Conteúdo extra ignorado em {terms_path} (pos {idx}): {exc}")
            break

    return sorted(set(terms), key=len, reverse=True)


def find_regex_matches(skill_content: str, terms: list[str], max_matches: int = 40) -> list[dict[str, str]]:
    """Gera dicas de recuperação (regex_matches) com trechos de contexto ao redor de cada termo."""
    matches: list[dict[str, str]] = []
    seen_spans: set[tuple[int, int]] = set()

    for term in terms:
        pattern = re.compile(rf"(?<!\w){re.escape(term)}(?!\w)", re.IGNORECASE)
        for m in pattern.finditer(skill_content):
            span = (m.start(), m.end())
            if span in seen_spans:
                continue
            seen_spans.add(span)

            start = max(0, m.start() - 80)
            end = min(len(skill_content), m.end() + 80)
            excerpt = skill_content[start:end].replace("\n", " ").strip()
            matches.append({"term": term, "excerpt": excerpt})
            if len(matches) >= max_matches:
                return matches

    return matches


def build_user_payload(
    skill_id: str,
    skill_content: str,
    regex_matches: list[dict[str, str]],
    codebook_rules: str,
) -> str:
    payload = {
        "skill_id": skill_id,
        "regex_matches": regex_matches,
        "codebook_rules": codebook_rules,
        "skill_content": skill_content,
    }
    return (
        "Analyze the following skill strictly according to the system instructions "
        "and return ONLY the JSON object conforming to the required schema.\n\n"
        f"{json.dumps(payload, ensure_ascii=False, indent=2)}"
    )


def strip_thinking_tags(text: str) -> str:
    """Remove blocos <think>...</think> e cercas Markdown caso o modelo os emita."""
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.DOTALL).strip()
    return cleaned


def call_ollama_structured(
    model: str,
    messages: list[dict[str, str]],
    num_ctx: int,
    host: str = OLLAMA_HOST,
    timeout: int = 600,
) -> str:
    body: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": False,
        "format": SkillClassification.model_json_schema(),
        "options": {
            "temperature": 0.0,
            "num_ctx": num_ctx,
            "num_predict": OUTPUT_TOKEN_RESERVE,
        },
    }
    if "qwen3" in model.lower():
        # Raciocínio ligado: o modelo analisa a skill antes de preencher o JSON.
        # O Ollama devolve o raciocínio em message.thinking, separado do JSON em message.content.
        body["think"] = True

    resp = requests.post(f"{host}/api/chat", json=body, timeout=timeout)
    if resp.status_code == 400 and "think" in body:
        body.pop("think", None)
        resp = requests.post(f"{host}/api/chat", json=body, timeout=timeout)
    resp.raise_for_status()
    return resp.json()["message"]["content"]


def make_incomplete_result(skill_id: str, status: str = "INCOMPLETE") -> SkillClassification:
    return SkillClassification(
        skill_id=skill_id,
        status=status,  # type: ignore[arg-type]
        presence=None,  # G6 / Cenário D: falha nunca vira rótulo negativo
        levels=LevelsResult(unit=None, integration=None, e2e=None),
        non_dynamic=None,
        evidence=[],
        review_required=True,
    )


def load_skills_from_dir(
    inputs_dir: Path,
    limit: int | None,
    random_sample: bool,
    seed: int,
) -> list[tuple[str, str]]:
    """Carrega pares (skill_id, skill_content) de arquivos .txt em inputs_dir."""
    files = sorted(inputs_dir.glob("*.txt"))
    if random_sample and limit is not None:
        rng = random.Random(seed)
        files = sorted(rng.sample(files, min(limit, len(files))))
    elif limit is not None:
        files = files[:limit]

    return [(p.stem, p.read_text(encoding="utf-8", errors="replace")) for p in files]


def classify_skill(
    skill_id: str,
    skill_content: str,
    system_prompt: str,
    terms: list[str],
    codebook_rules: str,
    model: str,
    max_ctx: int,
    host: str,
) -> tuple[SkillClassification, list[str]]:
    if not skill_content.strip():
        return make_incomplete_result(skill_id, status="INCOMPLETE"), ["Conteúdo vazio."]

    regex_matches: list[dict[str, str]] = []  # Especificação: regex fora do escopo, enviar lista vazia
    user_message = build_user_payload(skill_id, skill_content, regex_matches, codebook_rules)

    # Verifica limite de contexto ANTES de chamar a LLM
    input_tokens = estimate_tokens(system_prompt) + estimate_tokens(user_message)
    required_ctx = input_tokens + OUTPUT_TOKEN_RESERVE + SAFETY_MARGIN_TOKENS

    if required_ctx > max_ctx:
        # Tenta reduzir regex_matches antes de desistir
        user_message = build_user_payload(skill_id, skill_content, regex_matches[:10], codebook_rules)
        input_tokens = estimate_tokens(system_prompt) + estimate_tokens(user_message)
        required_ctx = input_tokens + OUTPUT_TOKEN_RESERVE + SAFETY_MARGIN_TOKENS

    if required_ctx > max_ctx:
        msg = (
            f"Entrada excede limite de contexto ({required_ctx} > {max_ctx} tokens). "
            "Seguindo regra G6: reportado como INCOMPLETE sem truncar."
        )
        return make_incomplete_result(skill_id, status="INCOMPLETE"), [msg]

    # Define num_ctx arredondado para múltiplos de 4096 (mínimo 8192)
    num_ctx = min(max_ctx, max(8192, math.ceil(required_ctx / 4096) * 4096))

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_message},
    ]

    last_issues: list[str] = []
    for attempt in range(2):
        raw_output = call_ollama_structured(model=model, messages=messages, num_ctx=num_ctx, host=host)
        cleaned = strip_thinking_tags(raw_output)

        try:
            parsed = SkillClassification.model_validate_json(cleaned)
            parsed.skill_id = skill_id
        except ValidationError as exc:
            last_issues = [f"JSON inválido (tentativa {attempt + 1}): {exc}"]
            messages.append({"role": "assistant", "content": raw_output})
            messages.append({
                "role": "user",
                "content": (
                    "Your previous response did not match the required JSON schema. "
                    f"Validation errors: {exc}. Return ONLY the corrected valid JSON object."
                ),
            })
            continue

        issues = validate_consistency(parsed, skill_content)
        if not issues:
            return parsed, []

        last_issues = issues
        if attempt == 0:
            messages.append({"role": "assistant", "content": cleaned})
            messages.append({
                "role": "user",
                "content": (
                    "Fix the following codebook/evidence issues and return ONLY the corrected JSON object. "
                    "Do NOT change status to 'INCOMPLETE' if the skill text is readable; keep status='OK' "
                    "and populate all required fields (presence, levels, non_dynamic):\n- "
                    + "\n- ".join(issues)
                ),
            })
        else:
            if parsed.status != "OK":
                return make_incomplete_result(skill_id, status=parsed.status), last_issues
            parsed.review_required = True
            return parsed, last_issues

    return make_incomplete_result(skill_id, status="ERROR"), last_issues


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Classifica as skills em arquivos .txt usando LLM local."
    )
    parser.add_argument("--inputs-dir", type=Path, default=Path("data/inputs"))
    parser.add_argument("--output-dir", type=Path, default=Path("output"))
    parser.add_argument("--prompt-file", type=Path, default=Path("prompts/system_prompt.txt"))
    parser.add_argument("--terms-file", type=Path, default=Path("config/termos_teste.json"))
    parser.add_argument("--model", type=str, default="qwen3:14b", help="Ex.: qwen3:14b ou gpt-oss:20b")
    parser.add_argument("--max-ctx", type=int, default=None, help="Sobrescreve teto de contexto (tokens).")
    parser.add_argument(
        "--limit",
        type=int,
        default=50,
        help="Quantidade máxima de skills a processar (padrão: 50; use 0 para todas).",
    )
    parser.add_argument(
        "--random-sample",
        action="store_true",
        help="Seleciona uma amostra aleatória reprodutível de --limit skills.",
    )
    parser.add_argument("--seed", type=int, default=42, help="Seed usada com --random-sample.")
    parser.add_argument("--skip-existing", action="store_true", help="Pula skills cujo JSON já existe.")
    parser.add_argument("--host", type=str, default=OLLAMA_HOST)
    args = parser.parse_args()

    if not args.prompt_file.exists():
        print(f"[erro] Prompt não encontrado em {args.prompt_file}", file=sys.stderr)
        sys.exit(1)

    effective_limit = None if args.limit <= 0 else args.limit

    skills = load_skills_from_dir(
        inputs_dir=args.inputs_dir,
        limit=effective_limit,
        random_sample=args.random_sample,
        seed=args.seed,
    )

    if not skills:
        print("[aviso] Nenhuma skill encontrada para processar.")
        sys.exit(0)

    model = ensure_model_ready(args.model, host=args.host)
    max_ctx = args.max_ctx or MODEL_MAX_CTX.get(model, DEFAULT_MAX_CTX)

    system_prompt = args.prompt_file.read_text(encoding="utf-8")
    terms: list[str] = []  # regex fora do escopo (regex_matches vai vazio)
    codebook_rules = COMPACT_CODEBOOK_RULES

    args.output_dir.mkdir(parents=True, exist_ok=True)
    print(f"[info] Modelo: {model} | Max Context: {max_ctx} tokens | Skills a processar: {len(skills)}")

    presence_counter: Counter[str] = Counter()
    level_counter: Counter[str] = Counter()
    review_count = 0
    warnings_log: dict[str, list[str]] = {}

    for skill_id, skill_content in tqdm(skills, desc="Classificando skills"):
        out_path = args.output_dir / f"{safe_filename(skill_id)}.json"
        if args.skip_existing and out_path.exists():
            continue

        try:
            result, warnings = classify_skill(
                skill_id=skill_id,
                skill_content=skill_content,
                system_prompt=system_prompt,
                terms=terms,
                codebook_rules=codebook_rules,
                model=model,
                max_ctx=max_ctx,
                host=args.host,
            )
        except Exception as exc:
            result = make_incomplete_result(skill_id, status="ERROR")
            warnings = [str(exc)]

        out_path.write_text(
            json.dumps(result.model_dump(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

        presence_counter[result.presence or result.status] += 1
        if result.levels.unit == "YES":
            level_counter["unit"] += 1
        if result.levels.integration == "YES":
            level_counter["integration"] += 1
        if result.levels.e2e == "YES":
            level_counter["e2e"] += 1
        if result.review_required:
            review_count += 1

        if warnings:
            warnings_log[skill_id] = warnings
            tqdm.write(f"[aviso] {skill_id}: {' | '.join(warnings)}")

    if warnings_log:
        warn_path = args.output_dir / "_execution_warnings.json"
        warn_path.write_text(
            json.dumps(warnings_log, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    print("\n=== Resumo da Execução ===")
    print(f"Presença (A0-A3): {dict(presence_counter)}")
    print(f"Níveis YES:       {dict(level_counter)}")
    print(f"Review required:  {review_count}/{len(skills)}")
    print(f"JSONs salvos em:  {args.output_dir.resolve()}")


if __name__ == "__main__":
    main()