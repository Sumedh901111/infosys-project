"""Bounded, privacy-safe Groq generation for the document and visual RAG paths."""
from __future__ import annotations

import json
import logging
import os
import re
import sys
from pathlib import Path

from dotenv import load_dotenv
from groq import Groq

BASE_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BASE_DIR / ".env")
API_KEY = os.getenv("GROQ_API_KEY")
if not API_KEY and "pytest" not in sys.modules:
    raise RuntimeError("GROQ_API_KEY is missing. Check the .env file in milestone1 root.")

client = Groq(api_key=API_KEY or "missing_key")
MODEL_NAME = "openai/gpt-oss-20b"
logger = logging.getLogger(__name__)

# The combined reservation leaves at least 1,400 TPM tokens of headroom.
MAX_INPUT_TOKENS = 5_500
MAX_COMPLETION_TOKENS = 1_100
RETRY_INPUT_TOKENS = 4_300
RETRY_COMPLETION_TOKENS = 1_100
MAX_CONTEXT_PASSAGES = 3
MAX_PASSAGE_TOKENS = 1_800
_MESSAGE_OVERHEAD_TOKENS = 64

_ENCODER = None
_TOKENIZER_INITIALIZED = False
TOKENIZER_NAME = "utf8_byte_upper_bound"


class GroqGenerationError(RuntimeError):
    """Safe generation failure with an internally useful HTTP status."""

    def __init__(self, message: str, *, status_code: int | None = None,
                 provider_code: str | None = None, request_id: str | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.provider_code = provider_code
        self.request_id = request_id


class GeneratedAnswer(str):
    """Generated text with the citation IDs actually present in its prompt."""

    def __new__(cls, text: str, source_ids: list[str]):
        value = super().__new__(cls, text)
        value.source_ids = source_ids
        return value


def _count_tokens(text: str) -> int:
    global _ENCODER, _TOKENIZER_INITIALIZED, TOKENIZER_NAME
    if not _TOKENIZER_INITIALIZED:
        _TOKENIZER_INITIALIZED = True
        try:
            import tiktoken

            _ENCODER = tiktoken.get_encoding("o200k_base")
            TOKENIZER_NAME = "o200k_base"
        except Exception:  # offline/missing tokenizer data must not block the app
            _ENCODER = None
            TOKENIZER_NAME = "utf8_byte_upper_bound"
            logger.warning("Tokenizer data is unavailable; using the conservative UTF-8 byte token bound.")
    if _ENCODER is not None:
        return len(_ENCODER.encode(text, disallowed_special=()))
    # Any token sequence cannot contain more tokens than UTF-8 bytes. This is
    # deliberately an upper bound; it avoids unsafe character/token ratios.
    return len(text.encode("utf-8"))


def _status_code(error: Exception) -> int | None:
    value = getattr(error, "status_code", None)
    if value is None:
        value = getattr(getattr(error, "response", None), "status_code", None)
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _provider_error_code(error: Exception) -> str | None:
    body = getattr(error, "body", None)
    if isinstance(body, dict):
        details = body.get("error") if isinstance(body.get("error"), dict) else body
        value = details.get("code") or details.get("type") if isinstance(details, dict) else None
        if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", value):
            return value
    return None


def _is_tpm_rate_limit(error: Exception) -> bool:
    body = getattr(error, "body", None)
    message = f"{error} {body or ''}".casefold()
    return any(term in message for term in ("tokens per minute", "tpm", "request tokens"))


def _passage_blocks(context: str) -> list[str]:
    text = str(context or "").strip()
    if not text:
        return []
    parts = re.split(r"(?m)(?=^(?:\[S\d+\]\s|Source ID:\s*\[S\d+\]))", text)
    return [part.strip() for part in parts if part.strip()]


def _citation_id(block: str) -> str | None:
    match = re.match(r"^(?:\[(S\d+)\]|Source ID:\s*\[(S\d+)\])", block)
    return next((group for group in match.groups() if group), None) if match else None


def _metadata_and_passage(block: str) -> tuple[str, str]:
    marker = "\nPassage:\n"
    if marker not in block:
        return block, ""
    metadata, passage = block.split(marker, 1)
    return metadata + marker, passage


def _compact_visual_evidence(visual_evidence: dict | str) -> str:
    if not isinstance(visual_evidence, dict):
        return str(visual_evidence or "")
    summary = visual_evidence.get("visual_summary") or {}
    assessment = visual_evidence.get("safety_assessment") or {}
    counts = assessment.get("person_counts") or {}
    people = []
    for person in assessment.get("person_assessments") or []:
        statuses = person.get("all_supported_items") or person.get("assessed_items") or []
        people.append({
            "person_id": person.get("person_id"),
            "person_confidence": person.get("person_confidence"),
            "items": [
                {
                    "item": item.get("item"),
                    "status": item.get("status"),
                    "evidence": [
                        {"class_name": evidence.get("class_name"), "confidence": evidence.get("confidence")}
                        for evidence in (item.get("positive_evidence") or []) + (item.get("negative_evidence") or [])
                    ],
                }
                for item in statuses if item.get("item") and item.get("status")
            ],
        })
    compact = {
        "direct_answer": summary.get("direct_answer"),
        "detected_class_counts": (
            summary.get("detected_class_counts")
            or visual_evidence.get("detected_class_summary") or {}
        ),
        "person_counts": {
            key: counts.get(key)
            for key in (
                "raw_person_detections", "qualifying_person_detections",
                "low_confidence_detections", "duplicate_detections", "final_unique_people",
            ) if counts.get(key) is not None
        },
        "person_assessments": people,
        "assessment_status": assessment.get("status"),
        "person_confidence_threshold": assessment.get("person_confidence_threshold"),
        "ppe_confidence_threshold": assessment.get("ppe_confidence_threshold"),
        "configured_required_items": assessment.get("configured_required_items"),
        "potential_violation_count": len(assessment.get("violation_details") or []),
        "unsupported_classes": summary.get("unsupported_classes") or [],
        "user_supplied_zone": visual_evidence.get("user_supplied_zone") or "Not specified",
        "zone_relevance": visual_evidence.get("zone_policy_relevance") or "zone_not_specified",
        "zone_relevance_summary": visual_evidence.get("zone_relevance_summary"),
    }
    return json.dumps(compact, separators=(",", ":"), ensure_ascii=False)


def _build_messages(
    *, system_prompt: str, question: str, context: str, visual_evidence: dict | str | None,
    input_budget: int, max_passages: int,
) -> tuple[list[dict[str, str]], dict[str, int]]:
    blocks = _passage_blocks(context)
    if not blocks and context.strip():
        blocks = [context.strip()]
    visual_str = _compact_visual_evidence(visual_evidence or {}) if visual_evidence is not None else ""
    header = f"QUESTION:\n{question.strip()}\n\n"
    if visual_str:
        header += f"VISUAL EVIDENCE (condensed, detector-derived):\n{visual_str}\n\n"
    context_header = "RETRIEVED POLICY PASSAGES:\n"
    instructions = (
        "Answer the question first. Use only supplied evidence; do not invent detections, people, policy, zones, or citations. "
        "Preserve every condition, exception, qualifier and modality from policy text. Do not generalize conditional PPE. "
        "Cite each policy claim immediately with the matching [S#] passage ID; cite only passages that directly support it. "
        "Treat uncertain visual evidence as insufficient, and never infer a violation from an absent positive detection. "
        "Use only user-supplied zones and preserve each source's zone classification. Do not claim full compliance from a configured PPE score."
    )
    suffix = "\n\nProvide a concise answer with a direct answer, visual findings when present, relevant cited policy, zone applicability, limitations, and safe next steps."
    chosen: list[str] = []
    skipped_oversized = 0
    for block in blocks:
        if len(chosen) >= max_passages:
            break
        _, passage = _metadata_and_passage(block)
        if passage and _count_tokens(passage) > MAX_PASSAGE_TOKENS:
            skipped_oversized += 1
            continue
        candidate = "\n\n".join(chosen + [block])
        user = header + context_header + candidate + suffix
        count = _count_tokens(system_prompt) + _count_tokens(user) + _MESSAGE_OVERHEAD_TOKENS
        if count <= input_budget:
            chosen.append(block)

    if chosen:
        passage_context = "\n\n".join(chosen)
    elif blocks:
        passage_context = "No complete retrieved passage fit the safe request budget; do not make document-based claims."
    else:
        passage_context = "No relevant policy evidence was retrieved. State that policy applicability cannot be verified."
    user_content = header + context_header + passage_context + suffix
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content},
    ]
    # Diagnostic categories contain lengths only, never prompt text or metadata values.
    metadata_tokens = sum(
        _count_tokens(_metadata_and_passage(block)[0]) for block in chosen
    )
    passage_tokens = sum(
        _count_tokens(_metadata_and_passage(block)[1]) for block in chosen
    )
    usage = {
        "system_instruction_tokens": _count_tokens(system_prompt),
        "question_tokens": _count_tokens(question),
        "visual_evidence_tokens": _count_tokens(visual_str),
        "source_metadata_tokens": metadata_tokens,
        "passage_tokens": passage_tokens,
        "selected_passages": len(chosen),
        "selected_source_ids": [source_id for block in chosen if (source_id := _citation_id(block))],
        "omitted_oversized_passages": skipped_oversized,
        "input_tokens_upper_bound": _count_tokens(system_prompt) + _count_tokens(user_content) + _MESSAGE_OVERHEAD_TOKENS,
        "max_completion_tokens": 0,
    }
    return messages, usage


DOCUMENT_SYSTEM = (
    "You are VigilantAI's safety-document assistant. Answer only from retrieved passages; say when evidence is insufficient. "
    "Preserve conditions, exceptions, qualifiers and modality exactly. Keep task-, exposure- and location-specific PPE conditional. "
    "Preserve every condition, exception, qualifier, and modality. Do not turn task-specific, exposure-specific, or location-specific PPE into a universal requirement. "
    "If evidence is missing, say the available documents do not provide enough information. "
    "Cite each factual policy claim immediately using only the supplied [S#] passage that directly supports it. Never invent facts or citations."
)

VISUAL_SYSTEM = (
    "You are VigilantAI, combining detector evidence with retrieved safety policy. Answer the question first. "
    "Use ONLY the supplied YOLO visual evidence and retrieved policy context. Never invent PPE detections, people, worker identities, workplace zones, or policies. "
    "Use the supplied visual direct_answer verbatim for person/PPE count questions. "
    "Never interpret absence of a positive PPE detection as proof that PPE is missing. Preserve insufficient_evidence; never convert it into a violation. "
    "Distinguish confirmed model detections from potential safety violations and detected, explicitly missing, and insufficient evidence. "
    "A Configured PPE Assessment Score is not overall workplace compliance; a 100% score does not mean that every workplace or regulatory requirement was satisfied. "
    "Never claim legal or regulatory compliance without supporting evidence. Preserve source conditions, exceptions, qualifiers, and modality. "
    "Never present conditional PPE as mandatory for every worker. "
    "Cite every policy claim immediately using only directly supporting supplied [S#] passages. Never invent citations or source details. "
    "Use only the user-supplied zone. Preserve per-source zone relevance exactly; never infer applicability. State clearly when the visual evidence or retrieved policy documents are insufficient, and when no policy passage is supplied, state that compliance cannot be verified. "
    "Use these sections in order: ### 1. Direct Answer; ### 2. Visual Evidence; ### 3. Potential Safety Violations; ### 4. Relevant Workplace Policy; ### 5. Policy Applicability to Supplied Zone; ### 6. Explanation; ### 7. Recommended Corrective Actions."
)


def _request(
    question: str, context: str, *, visual_evidence: dict | str | None = None,
) -> str:
    system_prompt = VISUAL_SYSTEM if visual_evidence is not None else DOCUMENT_SYSTEM
    configs = [
        (MAX_INPUT_TOKENS, MAX_COMPLETION_TOKENS, MAX_CONTEXT_PASSAGES),
        (RETRY_INPUT_TOKENS, RETRY_COMPLETION_TOKENS, 2),
    ]
    for attempt, (input_budget, completion_budget, passage_limit) in enumerate(configs):
        messages, diagnostics = _build_messages(
            system_prompt=system_prompt, question=question, context=context,
            visual_evidence=visual_evidence, input_budget=input_budget,
            max_passages=passage_limit,
        )
        diagnostics["max_completion_tokens"] = completion_budget
        diagnostics["reserved_request_tokens"] = diagnostics["input_tokens_upper_bound"] + completion_budget
        diagnostics["tokenizer"] = TOKENIZER_NAME
        diagnostics["attempt"] = attempt + 1
        if diagnostics["input_tokens_upper_bound"] > input_budget:
            raise GroqGenerationError(
                "The answer request could not be reduced to the safe token budget."
            )
        logger.info("Groq prompt token diagnostics: %s", diagnostics)
        try:
            kwargs = {
                "model": MODEL_NAME,
                "messages": messages,
                "temperature": 0.2,
                "max_completion_tokens": completion_budget,
            }
            if visual_evidence is not None:
                kwargs.update({"reasoning_effort": "low", "include_reasoning": False})
            response = client.chat.completions.create(**kwargs)
        except Exception as error:
            status = _status_code(error)
            retryable_limit = status == 413 or (status == 429 and _is_tpm_rate_limit(error))
            provider_code = _provider_error_code(error)
            request_id = getattr(error, "request_id", None)
            logger.warning(
                "Groq completion failed status=%s provider_code=%s request_id=%s exception_type=%s attempt=%d retryable_budget=%s",
                status, provider_code, request_id, type(error).__name__, attempt + 1, retryable_limit,
            )
            if attempt == 0 and retryable_limit:
                logger.info("Retrying Groq once with reduced passage and token budgets.")
                continue
            if status == 429:
                message = "The AI answer service is temporarily rate-limited. Visual analysis and retrieved passages are still available. Please retry shortly."
            elif status == 413:
                message = "The AI request remained too large after one safe reduction. Visual analysis and retrieved passages are still available."
            else:
                message = "AI answer generation request failed. Visual analysis and retrieved passages are still available."
            raise GroqGenerationError(
                message, status_code=status, provider_code=provider_code,
                request_id=request_id if isinstance(request_id, str) else None,
            ) from None

        choices = getattr(response, "choices", None) or []
        choice = choices[0] if choices else None
        message = getattr(getattr(choice, "message", None), "content", None)
        usage = getattr(response, "usage", None)
        actual_usage = {
            key: getattr(usage, key, None)
            for key in ("prompt_tokens", "completion_tokens", "total_tokens")
            if usage is not None and isinstance(getattr(usage, key, None), int)
        }
        logger.info(
            "Groq completion usage model=%s provider_usage=%s finish_reason=%s",
            MODEL_NAME, actual_usage or None, getattr(choice, "finish_reason", None),
        )
        response_diagnostic = {
            "finish_reason": getattr(choice, "finish_reason", None),
            "choices_count": len(choices),
            "content_type": type(message).__name__,
            "content_empty": not isinstance(message, str) or not message.strip(),
            "usage": actual_usage or None,
        }
        finish_reason = getattr(choice, "finish_reason", None)
        if finish_reason == "length":
            logger.warning("Groq visual completion contained no complete text: %s", response_diagnostic)
            if attempt == 0:
                logger.info("Retrying once with fewer policy passages after truncated completion.")
                continue
            raise GroqGenerationError(
                "The AI answer remained incomplete after one reduced-context retry because the completion token limit was reached."
            )
        if not isinstance(message, str) or not message.strip():
            reason = "no text was returned"
            logger.warning("Groq visual completion contained no text: %s", response_diagnostic)
            raise GroqGenerationError(f"The AI answer service returned no text; {reason}.")
        return GeneratedAnswer(message.strip(), diagnostics["selected_source_ids"])
    raise GroqGenerationError("AI answer generation failed after a reduced-context retry.")


def generate_answer(question: str, context: str) -> str:
    return _request(question, context)


def generate_visual_policy_answer(question: str, visual_evidence: dict | str, context: str) -> str:
    return _request(question, context, visual_evidence=visual_evidence)
