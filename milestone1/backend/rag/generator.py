import json
import logging
import os
import re
import sys
from pathlib import Path

from dotenv import load_dotenv
from groq import Groq


# ==========================================
# CONFIGURATION
# ==========================================

# Load .env from milestone1 root directory
BASE_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BASE_DIR / ".env")

API_KEY = os.getenv("GROQ_API_KEY")

if not API_KEY and "pytest" not in sys.modules:
    raise RuntimeError(
        "GROQ_API_KEY is missing. Check the .env file in milestone1 root."
    )

client = Groq(api_key=API_KEY or "missing_key")

MODEL_NAME = "openai/gpt-oss-20b"
logger = logging.getLogger(__name__)


def _safe_groq_error_message(error: Exception, sensitive_values: tuple[str, ...]) -> str:
    message = str(error)
    for value in sensitive_values:
        if value:
            message = message.replace(value, "[REDACTED]")
    message = re.sub(r"(?i)bearer\s+\S+", "Bearer [REDACTED]", message)
    message = re.sub(r"(?i)(api[_ -]?key\s*[:=]\s*)\S+", r"\1[REDACTED]", message)
    return message[:1000]


def _completion_usage(usage: object) -> dict[str, int] | None:
    if usage is None:
        return None
    fields = ("prompt_tokens", "completion_tokens", "total_tokens")
    values = {
        field: value
        for field in fields
        if isinstance((value := getattr(usage, field, None)), int)
    }
    return values or None


# ==========================================
# EXISTING RAG ANSWER GENERATION
# ==========================================

def generate_answer(question: str, context: str) -> str:

    response = client.chat.completions.create(
        model=MODEL_NAME,
        messages=[
            {
                "role": "system",
                "content": (
                    "You are VigilantAI's document intelligence assistant. "
                    "Answer questions using ONLY the supplied document context. "
                    "Do not invent facts. If the context does not contain "
                    "the answer, clearly say that the available documents "
                    "do not provide enough information."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"DOCUMENT CONTEXT:\n{context}\n\n"
                    f"QUESTION:\n{question}"
                ),
            },
        ],
        temperature=0.2,
        max_completion_tokens=1000,
    )

    return response.choices[0].message.content or ""


# ==========================================
# MILESTONE 3: VISUAL + DOCUMENT RAG
# ==========================================

def generate_visual_policy_answer(
    question: str,
    visual_evidence: dict | str,
    context: str,
) -> str:
    system_prompt = (
        "You are VigilantAI, an AI workplace safety assistant combining visual PPE detection "
        "evidence with retrieved company safety policy documents.\n\n"
        "STRICT OPERATIONAL RULES:\n"
        "1. Use ONLY the supplied YOLO visual evidence and retrieved document context. Cite policy claims only when they are supported by retrieved text.\n"
        "2. Never invent PPE detections, people, worker identities, workplace zones, or policies.\n"
        "3. Never interpret absence of a positive PPE detection as proof that PPE is missing. "
        "A missing positive detection alone does not prove a violation; only explicit negative detections "
        "(e.g., no_helmet, no_goggle) or explicit missing signals support potential violations. "
        "Preserve 'insufficient_evidence' behavior and never convert it into a violation.\n"
        "4. Any numerical safety score is the 'Configured PPE Assessment Score' evaluated exclusively "
        "against currently configured required PPE items, not overall workplace compliance. "
        "A score of 100% indicates that all currently configured required items had sufficient positive visual evidence; "
        "it does NOT mean that every workplace, site, or regulatory policy requirement was satisfied. "
        "Never describe or cite a 100% score as proof of full workplace policy compliance.\n"
        "5. Distinguish confirmed model detections from potential safety violations.\n"
        "6. Do not infer workplace zones from images. Only reference zones explicitly supplied by the user.\n"
        "7. If safety assessment status is 'not_available' or 'failed', clearly preserve that uncertainty.\n"
        "8. State clearly when the visual evidence or retrieved policy documents are insufficient or unavailable. "
        "If no relevant policy documents were retrieved, explicitly state that policy evidence is unavailable and "
        "that safety compliance cannot be verified against official policy.\n"
        "9. Never claim legal or regulatory compliance without supporting evidence. Do not claim violations are legally confirmed.\n"
        "10. Do not claim that a person is unsafe based only on unrelated detections.\n"
        "11. CONSERVATIVE ZONE-AWARE POLICY RELEVANCE:\n"
        "    - Treat visual_evidence.zone_evaluation.sources_evaluated as the authoritative per-source classification.\n"
        "    - Preserve each retrieved source's classification exactly: 'zone_match' means an explicit supplied-zone match, 'zone_mismatch' means an identifiable different zone, and 'zone_not_specified' means no identifiable zone was found.\n"
        "    - Never convert 'zone_not_specified' into 'zone_mismatch'; never invent source IDs, zone names, or source classifications.\n"
        "    - The overall classification may be 'exact_zone_match', 'zone_not_specified', or 'zone_mismatch'; do not let it override per-source classifications.\n"
        "    - In '### 3. Relevant Policy', distinguish confirmed applicable policies (zone_match) from unverified (zone_not_specified) and mismatched (zone_mismatch) sources.\n"
        "    - If overall classification is 'exact_zone_match', only sources individually marked 'zone_match' are confirmed for the supplied zone; distinguish all other sources.\n"
        "    - If classification is 'zone_not_specified' or no zone-specific evidence exists, explicitly state that policy applicability to the supplied zone could not be verified (treat retrieved policies as unverified general evidence).\n"
        "    - If classification is 'zone_mismatch', explicitly state that the retrieved policies specify different workplace zones and are not confirmed for the user-supplied zone.\n"
        "    - Never claim a policy is applicable to a supplied zone when the retrieved evidence does not establish that connection.\n"
        "    - Do not invent zone names or infer zone equivalence.\n\n"
        "REQUIRED RESPONSE STRUCTURE:\n"
        "You must structure your response using the following headings:\n"
        "### 1. Visual Evidence\n"
        "### 2. Potential Safety Violations\n"
        "### 3. Relevant Policy\n"
        "### 4. Explanation\n"
        "### 5. Recommended Corrective Actions"
    )

    if isinstance(visual_evidence, dict):
        visual_str = json.dumps(visual_evidence, indent=2)
    else:
        visual_str = str(visual_evidence)

    user_content = (
        f"QUESTION:\n{question}\n\n"
        f"YOLO VISUAL EVIDENCE & SAFETY ASSESSMENT:\n{visual_str}\n\n"
        f"RETRIEVED POLICY CONTEXT:\n{context}\n\n"
        "Analyze the visual evidence and retrieved safety policies following all core rules, "
        "strictly distinguishing confirmed applicable policies from unverified policies. "
        "Provide your structured response with the required headings."
    )

    try:
        response = client.chat.completions.create(
            model=MODEL_NAME,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            temperature=0.2,
            max_completion_tokens=4096,
            reasoning_effort="low",
            include_reasoning=False,
        )
    except Exception as error:
        safe_message = _safe_groq_error_message(
            error,
            (API_KEY or "", question, system_prompt, user_content, visual_str, context),
        )
        logger.error(
            "Groq visual completion request failed exception_type=%s message=%s",
            type(error).__name__,
            safe_message,
        )
        raise RuntimeError("Groq chat completion request failed.") from None

    choices = getattr(response, "choices", None) or []
    choice = choices[0] if choices else None
    message = getattr(choice, "message", None)
    content = getattr(message, "content", None)
    finish_reason = getattr(choice, "finish_reason", None)
    tool_calls = getattr(message, "tool_calls", None) or []
    refusal = getattr(message, "refusal", None)
    content_is_text = isinstance(content, str)
    content_is_empty = not content_is_text or not content.strip()
    usage = _completion_usage(getattr(response, "usage", None))
    diagnostic = {
        "model": MODEL_NAME,
        "finish_reason": finish_reason,
        "choices_count": len(choices),
        "content_type": type(content).__name__ if content is not None else "NoneType",
        "content_empty": content_is_empty,
        "tool_call_count": len(tool_calls),
        "refusal_present": bool(refusal),
        "usage": usage,
    }
    if content_is_empty:
        logger.warning("Groq visual completion contained no text: %s", diagnostic)
        if finish_reason == "length":
            reason = "completion token limit reached before text was returned"
        elif refusal:
            reason = "model returned a refusal without text content"
        elif tool_calls:
            reason = "model returned tool calls without text content"
        else:
            reason = "model returned no text content"
        raise RuntimeError(f"Groq {reason}.")

    logger.info("Groq visual completion response: %s", diagnostic)
    return content.strip()
