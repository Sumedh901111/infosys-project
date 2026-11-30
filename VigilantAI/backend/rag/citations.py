"""Deterministic validation of generated citations and evidence-bound claims."""
from __future__ import annotations

import re
from collections.abc import Iterable

CITATION_RE = re.compile(r"(?<!\\)\[(S\d+)\]")
_ABSTENTION_RE = re.compile(
    r"\b(?:insufficient (?:information|evidence)|not enough information|"
    r"do not establish|does not establish|not specified|not available|unavailable|"
    r"could not (?:find|verify|confirm|determine)|cannot (?:verify|confirm|determine)|"
    r"cannot be determined|documents? do not (?:say|state|specify|provide)|"
    r"does not provide enough)\b",
    re.I,
)
_STOP = {
    "a", "an", "and", "are", "as", "at", "be", "been", "before", "being", "by",
    "can", "could", "did", "do", "does", "for", "from", "had", "has", "have", "he",
    "her", "here", "his", "how", "i", "if", "in", "into", "is", "it", "its", "may",
    "me", "must", "of", "on", "or", "our", "shall", "should", "that", "the", "their",
    "them", "there", "these", "they", "this", "those", "to", "under", "was", "were",
    "what", "when", "where", "which", "who", "why", "will", "with", "would", "you",
}
_CONDITION_CUES = {
    "if", "when", "unless", "only", "during", "while", "near", "inside", "within",
    "before", "after", "entering", "handling", "operating", "performing", "in", "at",
}
_PROHIBITION = re.compile(r"\b(?:prohibit(?:ed|s)?|forbidden|not allowed|must not|shall not|cannot use)\b", re.I)
_REQUIREMENT = re.compile(r"\b(?:required|mandatory|must wear|must use|shall wear|shall use)\b", re.I)
_OPTIONAL = re.compile(r"\b(?:not required|not mandatory|optional|may wear|may use|can wear|can use|permitted)\b", re.I)
_RECOMMENDATION = re.compile(r"\b(?:should|recommended|advised)\b", re.I)


def _normal_word(word: str) -> str:
    value = word.casefold()
    aliases = {
        "hardhat": "helmet", "hardhats": "helmet", "helmets": "helmet",
        "goggles": "goggle", "glasses": "goggle", "spectacles": "goggle",
        "boots": "boot", "footwear": "boot", "shoes": "boot",
        "gloves": "glove", "welders": "weld", "welding": "weld",
        "workers": "worker", "personnel": "person", "people": "person",
    }
    if value in aliases:
        return aliases[value]
    for suffix in ("ing", "ers", "ies", "ed", "es", "s"):
        if len(value) > len(suffix) + 3 and value.endswith(suffix):
            value = value[:-len(suffix)] + ("y" if suffix == "ies" else "")
            break
    return value


def _terms(text: str) -> set[str]:
    plain = re.sub(r"`([^`]*)`|[*_~]", lambda match: match.group(1) or "", str(text))
    return {
        _normal_word(token)
        for token in re.findall(r"[a-z0-9]+", plain.casefold())
        if len(token) > 2 and token not in _STOP
    }


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"(?<=[.!?;])\s+", text.strip()) if part.strip()]


def _condition_anchors(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", text.casefold())
    anchors: set[str] = set()
    for index, word in enumerate(words):
        if word in _CONDITION_CUES:
            anchors.update(_normal_word(item) for item in words[index + 1:index + 5] if item not in _STOP and len(item) > 2)
    for phrase in ("carrying out", "engaged in", "manual handling"):
        if phrase in text.casefold():
            anchors.update(_terms(text.casefold().split(phrase, 1)[1][:70]))
    return anchors


def _source_supports_claim(claim: str, source_text: str) -> bool:
    claim_terms = _terms(claim)
    if not claim_terms:
        return False
    best = None
    best_overlap = set()
    for sentence in _sentences(source_text) or [source_text]:
        sentence_terms = _terms(sentence)
        overlap = claim_terms & sentence_terms
        if len(overlap) > len(best_overlap):
            best, best_overlap = sentence, overlap
    if not best or len(best_overlap) < min(2, len(claim_terms)):
        return False
    if len(best_overlap) / len(claim_terms) < 0.25:
        return False

    source_prohibited = bool(_PROHIBITION.search(best))
    claim_prohibited = bool(_PROHIBITION.search(claim))
    source_required = bool(_REQUIREMENT.search(best)) and not bool(_OPTIONAL.search(best))
    claim_required = bool(_REQUIREMENT.search(claim)) and not bool(_OPTIONAL.search(claim))
    if source_prohibited and (claim_required or not claim_prohibited):
        return False
    if source_required and claim_prohibited:
        return False
    source_modality = (
        "prohibited" if source_prohibited else
        "optional" if _OPTIONAL.search(best) else
        "recommended" if _RECOMMENDATION.search(best) else
        "required" if source_required else None
    )
    claim_modality = (
        "prohibited" if claim_prohibited else
        "optional" if _OPTIONAL.search(claim) else
        "recommended" if _RECOMMENDATION.search(claim) else
        "required" if claim_required else None
    )
    if source_modality and claim_modality and source_modality != claim_modality:
        return False

    conditions = _condition_anchors(best)
    if conditions and not (conditions & _terms(claim)):
        return False
    return True


def _visual_supports_claim(claim: str, visual_evidence: dict | None) -> bool:
    if not visual_evidence:
        return False
    lowered = claim.casefold()
    summary = visual_evidence.get("visual_summary") or {}
    number_words = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
                    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
    count_match = re.search(r"\b(\d+|zero|one|two|three|four|five|six|seven|eight|nine|ten)\s+(?:(?:unique|detected)\s+)?(people|persons|workers|helmets?|hardhats?|vests?|gloves?|boots?|goggles?)\b", lowered)
    if count_match:
        claimed_count = int(count_match.group(1)) if count_match.group(1).isdigit() else number_words[count_match.group(1)]
        target = count_match.group(2)
        if target in {"people", "persons", "workers"}:
            expected = summary.get("unique_person_count")
            ppe_terms = {
                "helmet": ("helmet", "hardhat"), "hardhat": ("helmet", "hardhat"),
                "vest": ("vest",), "glove": ("glove", "gloves"),
                "boot": ("boot", "boots"), "goggle": ("goggle", "goggles"),
            }
            ppe_key = next((key for key, forms in ppe_terms.items() if any(re.search(rf"\b{form}\b", lowered) for form in forms)), None)
            if ppe_key and re.search(r"\b(?:wear|wearing|with|equipped|associated)\b", lowered):
                expected = sum(
                    1 for person in summary.get("person_assessments", [])
                    if person.get("observed_ppe", {}).get(ppe_key)
                )
        else:
            class_aliases = {
                "helmets": {"helmet", "hardhat"}, "helmet": {"helmet", "hardhat"},
                "hardhats": {"helmet", "hardhat"}, "hardhat": {"helmet", "hardhat"},
                "vest": {"vest"}, "vests": {"vest"}, "glove": {"glove", "gloves"},
                "gloves": {"glove", "gloves"}, "boot": {"boot", "boots"}, "boots": {"boot", "boots"},
                "goggle": {"goggle", "goggles"}, "goggles": {"goggle", "goggles"},
            }
            counts = summary.get("detected_class_counts") or {}
            expected = sum(value for label, value in counts.items() if str(label).casefold() in class_aliases[target])
        return isinstance(expected, int) and claimed_count == expected
    detections = visual_evidence.get("detections") or []
    explicit_labels = " ".join(str(d.get("class_name", "")) for d in detections)
    if _terms(claim) & _terms(explicit_labels):
        return True
    if not detections and re.search(r"\b(no (?:ppe|objects?|classes|people) (?:were )?detected|no detections)\b", lowered):
        return True
    assessment = visual_evidence.get("safety_assessment") or {}
    if _terms(claim) & _terms(str(assessment)) and len(_terms(claim) & _terms(str(assessment))) >= 2:
        return True
    # This uncertainty rule is supplied by the detector workflow itself.
    return "insufficient visual evidence" in lowered or "not proof it is missing" in lowered


def _citation_only_prefix(text: str) -> tuple[list[str], str]:
    citations = []
    rest = text.lstrip()
    while True:
        match = re.match(r"^\[(S\d+)\]\s*", rest)
        if not match:
            break
        citations.append(match.group(1))
        rest = rest[match.end():]
    return citations, rest


def _split_claims(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    claims: list[str] = []
    for part in parts:
        prefix_ids, rest = _citation_only_prefix(part)
        if prefix_ids and claims:
            claims[-1] += " " + " ".join(f"[{cid}]" for cid in prefix_ids)
        if rest.strip():
            claims.append(rest.strip())
    return claims or [text.strip()]


def validate_grounded_answer(
    answer: str,
    sources: list[dict],
    *,
    visual_evidence: dict | None = None,
) -> dict:
    """Keep only text-supported claims, binding citations to actual retrieved passages."""
    by_id = {
        str(source.get("citation") or source.get("source_id")): source
        for source in sources
        if source.get("citation") or source.get("source_id")
    }
    removed_ids: set[str] = set()
    used_ids: set[str] = set()
    removed_claims = 0
    visual_supported_claims = 0
    output_lines: list[str] = []
    lines = str(answer or "").splitlines()
    in_visual_section = False
    table_header_next = False

    for index, original_line in enumerate(lines):
        line = original_line.rstrip()
        stripped = line.strip()
        if not stripped:
            output_lines.append("")
            continue
        heading_match = re.match(r"^\s*#{1,6}\s+(.*)$", line)
        if heading_match:
            heading_text = heading_match.group(1)
            in_visual_section = bool(re.match(r"(?:\d+[.)]\s*)?(?:visual evidence|direct answer)\b", heading_text, re.I))
            if not CITATION_RE.search(line):
                output_lines.append(line)
                continue

        if stripped.startswith("|") and index + 1 < len(lines) and re.match(r"\s*\|?\s*:?-{3,}", lines[index + 1]):
            output_lines.append(line)
            table_header_next = True
            continue
        if table_header_next and re.match(r"\s*\|?\s*:?-{3,}", stripped):
            output_lines.append(line)
            table_header_next = False
            continue

        list_prefix = ""
        list_match = re.match(r"^(\s*(?:[-*+]\s+|\d+[.)]\s+))", line)
        if list_match:
            list_prefix = list_match.group(1)
            line = line[len(list_prefix):]
        claims = _split_claims(line)
        retained_claims = []
        for claim in claims:
            ids = [item.group(1) for item in CITATION_RE.finditer(claim)]
            valid_ids = []
            for source_id in ids:
                if source_id not in by_id:
                    removed_ids.add(source_id)
                else:
                    valid_ids.append(source_id)
            claim_text = CITATION_RE.sub("", claim).strip()
            if not claim_text:
                continue
            if _ABSTENTION_RE.search(claim_text):
                retained_claims.append(claim_text)
                continue
            supported_ids = [
                source_id for source_id in dict.fromkeys(valid_ids)
                if _source_supports_claim(claim_text, str(by_id[source_id].get("text") or ""))
            ]
            if not supported_ids:
                # Models can omit a citation or attach a related but wrong source.
                # Recover only by matching the claim directly to a retrieved passage;
                # this never creates a source ID or metadata.
                supported_ids = [
                    source_id for source_id, source in by_id.items()
                    if _source_supports_claim(claim_text, str(source.get("text") or ""))
                ]
            visual_supported = in_visual_section and _visual_supports_claim(claim_text, visual_evidence)
            if supported_ids:
                used_ids.update(supported_ids)
                clean_text = re.sub(r"\s+([,.;:!?])", r"\1", claim_text).strip()
                ending = re.search(r"([.!?]+)$", clean_text)
                punctuation = ending.group(1) if ending else ""
                if ending:
                    clean_text = clean_text[:-len(punctuation)].rstrip()
                citations = " ".join(f"[{source_id}]" for source_id in supported_ids)
                retained_claims.append(f"{clean_text} {citations}{punctuation}".strip())
            elif visual_supported:
                visual_supported_claims += 1
                retained_claims.append(claim_text)
            else:
                removed_claims += 1
        if retained_claims:
            output_lines.append(list_prefix + " ".join(retained_claims))

    cleaned = "\n".join(output_lines).strip()
    if not cleaned or not used_ids and not visual_supported_claims and not _ABSTENTION_RE.search(cleaned):
        if sources:
            cleaned = (
                "Relevant passages were retrieved, but the generated claims could not be "
                "verified against them. Review the retrieved passages below."
            )
        else:
            cleaned = "The retrieved documents do not provide enough information to support a reliable answer."
    final_sources = [source for source in sources if str(source.get("citation") or source.get("source_id")) in used_ids]
    return {
        "answer": cleaned,
        "sources": final_sources,
        "cited_source_ids": [str(source.get("citation") or source.get("source_id")) for source in final_sources],
        "invalid_citations_removed": sorted(removed_ids),
        "unsupported_claims_removed": removed_claims,
        "visual_supported_claims": visual_supported_claims,
    }
