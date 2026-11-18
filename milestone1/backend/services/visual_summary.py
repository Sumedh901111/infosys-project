from __future__ import annotations

import re
from collections import Counter


_PPE_ALIASES = {
    "helmet": {"helmet", "hardhat"},
    "vest": {"vest"},
    "glove": {"glove", "gloves"},
    "boot": {"boot", "boots"},
    "goggle": {"goggle", "goggles"},
}

_MODEL_CLASSES = [
    "helmet", "gloves", "vest", "boots", "goggles", "none", "Person",
    "no_helmet", "no_goggle", "no_gloves", "no_boots",
]


def build_visual_summary(*args, **kwargs) -> dict:
    """Summarize detector output without inferring absent classes or PPE."""
    question = ""
    detections = []
    assessment = {}

    if len(args) == 3:
        if isinstance(args[0], str):
            question, detections, assessment = args[0], args[1], args[2]
        else:
            detections, assessment, question = args[0], args[1], args[2]
    elif len(args) == 2:
        if isinstance(args[0], str):
            question, detections = args[0], args[1]
        elif isinstance(args[1], dict) and isinstance(args[0], list):
            detections, assessment = args[0], args[1]
        else:
            question, assessment = args[0], args[1]
    elif len(args) == 1:
        if isinstance(args[0], str):
            question = args[0]
        elif isinstance(args[0], list):
            detections = args[0]
        elif isinstance(args[0], dict):
            assessment = args[0]

    if "query" in kwargs:
        question = kwargs["query"]
    if "question" in kwargs:
        question = kwargs["question"]
    if "detections" in kwargs:
        detections = kwargs["detections"]
    if "assessment" in kwargs:
        assessment = kwargs["assessment"]

    detections = detections or []
    assessment = assessment or {}
    counts = Counter(str(item.get("class_name", "Unknown")) for item in detections)
    people = assessment.get("person_assessments", [])
    assessment_status = assessment.get("status")
    valid_people = assessment.get("unique_person_count")
    if not isinstance(valid_people, int):
        valid_people = None if assessment_status in {"failed", "not_available"} else len(people)

    p_counts = assessment.get("person_counts") or {}
    raw_people = (
        p_counts.get("raw_detections")
        or p_counts.get("raw_person_detections")
        or assessment.get("raw_person_detection_count")
        or counts.get("Person", counts.get("person", 0))
    )
    qualifying_people = (
        p_counts.get("qualifying_detections")
        or p_counts.get("qualifying_person_detections")
        or assessment.get("qualifying_person_count")
        or (valid_people if valid_people is not None else 0)
    )
    low_conf_people = (
        p_counts.get("low_confidence_detections")
        or assessment.get("low_confidence_person_count", 0)
    )
    dup_people = (
        p_counts.get("duplicate_detections")
        or assessment.get("duplicate_person_count", 0)
    )

    summary = {
        "detected_class_counts": dict(counts),
        "raw_person_detection_count": raw_people,
        "qualifying_person_count": qualifying_people,
        "low_confidence_person_count": low_conf_people,
        "duplicate_person_count": dup_people,
        "unique_person_count": valid_people,
        "person_counts": assessment.get("person_counts", {
            "raw_person_detections": raw_people,
            "qualifying_person_detections": qualifying_people,
            "low_confidence_detections": low_conf_people,
            "duplicate_detections": dup_people,
            "final_unique_people": valid_people,
        }),
        "explicit_violation_count": len(assessment.get("violation_details", [])),
        "person_assessments": people,
        "supported_model_classes": _MODEL_CLASSES,
        "unsupported_classes": [
            {"item": "hearing_protection", "reason": "Not trained in YOLO model checkpoint"},
            {"item": "respirator", "reason": "Not trained in YOLO model checkpoint"},
            {"item": "face_shield", "reason": "Not trained in YOLO model checkpoint"},
            {"item": "safety_harness", "reason": "Not trained in YOLO model checkpoint"},
            {"item": "no_vest", "reason": "Explicit missing-vest class not trained in YOLO model checkpoint"},
        ],
    }

    normalized = re.sub(r"[^a-z0-9]+", " ", question.casefold()).strip()

    # Question Type 1: Gloves, boots, and goggles question
    # e.g., "Are gloves, boots and safety goggles detected?"
    if re.search(r"\b(glove|gloves|boot|boots|goggle|goggles)\b", normalized) and (
        re.search(r"\bare\b.*\bdetected\b", normalized)
        or re.search(r"\bany\b.*\b(glove|boot|goggle)", normalized)
        or re.search(r"\b(gloves?|boots?|goggles?)\s+and\s+(gloves?|boots?|goggles?)\b", normalized)
    ):
        gloves_count = sum(v for k, v in counts.items() if k.casefold() in _PPE_ALIASES["glove"])
        boots_count = sum(v for k, v in counts.items() if k.casefold() in _PPE_ALIASES["boot"])
        goggles_count = sum(v for k, v in counts.items() if k.casefold() in _PPE_ALIASES["goggle"])

        missing_gloves = counts.get("no_gloves", 0)
        missing_boots = counts.get("no_boots", 0)
        missing_goggles = counts.get("no_goggle", 0)

        parts = []
        if gloves_count == 0 and missing_gloves == 0:
            parts.append("gloves: not detected (0 detections)")
        else:
            parts.append(f"gloves: {gloves_count} detected" + (f", {missing_gloves} explicit missing" if missing_gloves else ""))

        if boots_count == 0 and missing_boots == 0:
            parts.append("boots: not detected (0 detections)")
        else:
            parts.append(f"boots: {boots_count} detected" + (f", {missing_boots} explicit missing" if missing_boots else ""))

        if goggles_count == 0 and missing_goggles == 0:
            parts.append("safety goggles: not detected (0 detections)")
        else:
            parts.append(f"safety goggles: {goggles_count} detected" + (f", {missing_goggles} explicit missing" if missing_goggles else ""))

        summary["direct_answer"] = (
            f"Image detections: {'; '.join(parts)}. "
            "These detections do not by themselves establish worker-level compliance. "
            "A class not detected may be occluded, distant, or outside the frame; compliance for these items "
            "cannot be verified from this image alone."
        )
        return summary

    # Question Type 2: Are all workers wearing helmets?
    if re.search(r"\b(?:all|every)\b.*\b(?:workers?|people|persons?)\b.*\b(?:helmets?|hardhats?)\b", normalized) or (
        re.search(r"\b(?:wear|wearing)\b.*\b(?:helmets?|hardhats?)\b", normalized) and re.search(r"\b(?:all|everyone|every)\b", normalized)
    ):
        if not people or valid_people == 0:
            summary["direct_answer"] = "No workers were identified in the image to assess helmet compliance."
            return summary

        helmet_present_people = [
            p["person_id"] for p in people
            if any(item.get("item") == "helmet" and item.get("status") == "present" for item in p.get("assessed_items", []))
        ]
        explicit_missing_people = [
            p["person_id"] for p in people
            if any(item.get("item") == "helmet" and item.get("status") in ("missing", "explicitly_missing") for item in p.get("assessed_items", []))
        ]
        below_thresh_people = [
            p["person_id"] for p in people
            if any(item.get("item") == "helmet" and item.get("status") == "detected_below_threshold" for item in p.get("assessed_items", []))
        ]

        if len(helmet_present_people) == valid_people:
            summary["direct_answer"] = f"Yes, all {valid_people} unique workers are confirmed to be wearing safety helmets with high confidence."
        elif explicit_missing_people:
            summary["direct_answer"] = (
                f"No, explicit missing helmet detections were observed for {len(explicit_missing_people)} worker(s) ({', '.join(explicit_missing_people)}). "
                f"Helmets were confirmed on {len(helmet_present_people)} of {valid_people} worker(s)."
            )
        else:
            unconfirmed = valid_people - len(helmet_present_people)
            notes = []
            if below_thresh_people:
                notes.append(f"{len(below_thresh_people)} worker(s) had helmet detections below the 0.70 confidence threshold")
            summary["direct_answer"] = (
                f"Safety helmets are confirmed on {len(helmet_present_people)} of {valid_people} assessed unique workers ({', '.join(helmet_present_people)}). "
                f"For the remaining {unconfirmed} worker(s), helmets were not confirmed with high confidence"
                + (f" ({'; '.join(notes)})" if notes else "") + "; "
                "absence of a positive detection is not proof of a violation, as items may be partially occluded or outside the camera's angle of view. "
                "No explicit 'no_helmet' detections were observed."
            )
        return summary

    # Question Type 3: Are all workers wearing safety vests?
    if re.search(r"\b(?:all|every)\b.*\b(?:workers?|people|persons?)\b.*\b(?:vests?)\b", normalized) or (
        re.search(r"\b(?:wear|wearing)\b.*\b(?:vests?)\b", normalized) and re.search(r"\b(?:all|everyone|every)\b", normalized)
    ):
        if not people or valid_people == 0:
            summary["direct_answer"] = "No workers were identified in the image to assess safety vest compliance."
            return summary

        vest_present_people = [
            p["person_id"] for p in people
            if any(item.get("item") == "vest" and item.get("status") == "present" for item in p.get("assessed_items", []))
        ]
        explicit_missing_people = [
            p["person_id"] for p in people
            if any(item.get("item") == "vest" and item.get("status") in ("missing", "explicitly_missing") for item in p.get("assessed_items", []))
        ]
        below_thresh_people = [
            p["person_id"] for p in people
            if any(item.get("item") == "vest" and item.get("status") == "detected_below_threshold" for item in p.get("assessed_items", []))
        ]

        if len(vest_present_people) == valid_people:
            summary["direct_answer"] = f"Yes, all {valid_people} unique workers are confirmed to be wearing safety vests with high confidence."
        elif explicit_missing_people:
            summary["direct_answer"] = (
                f"No, explicit missing safety vest detections were observed for {len(explicit_missing_people)} worker(s) ({', '.join(explicit_missing_people)})."
            )
        else:
            unconfirmed = valid_people - len(vest_present_people)
            notes = []
            if below_thresh_people:
                notes.append(f"{len(below_thresh_people)} worker(s) had vest detections below the 0.70 threshold")
            summary["direct_answer"] = (
                f"Safety vests are confirmed on {len(vest_present_people)} of {valid_people} assessed unique workers ({', '.join(vest_present_people)}). "
                f"For the remaining {unconfirmed} worker(s), safety vests were not confirmed with high confidence"
                + (f" ({'; '.join(notes)})" if notes else "") + "; "
                "absence of detection is not proof of absence or a violation. "
                "Note that explicit 'no_vest' is not a supported class in the trained model."
            )
        return summary

    # Question Type 4: How many ... questions
    count_match = re.search(r"\bhow many\b.*\b(people|persons|workers|helmets|hardhats|vests|gloves|boots|goggles)\b", normalized)
    if count_match:
        target = count_match.group(1)
        people_with_ppe = bool(re.search(r"\bhow many\b.*\b(?:people|persons|workers)\b.*\b(?:wear|wearing|with|equipped)\b", normalized))
        if target in {"people", "persons", "workers"} and not people_with_ppe:
            if valid_people is None:
                summary["direct_answer"] = f"A unique person count is unavailable because the person assessment status is {assessment_status or 'unknown'}; the detector returned {raw_people} person detection(s)."
            elif low_conf_people > 0 or raw_people != valid_people:
                summary["direct_answer"] = (
                    f"The assessed count is {valid_people} unique person(s) "
                    f"(identified from {qualifying_people} qualifying person detection(s) meeting the confidence threshold, "
                    f"out of {raw_people} raw person detections; {low_conf_people} low-confidence detection(s) were excluded, "
                    "so this count may be an underestimate)."
                )
            else:
                summary["direct_answer"] = f"The detector assessed {valid_people} unique person(s) from {raw_people} qualifying person detection(s)."
        else:
            alias = {"helmets": "helmet", "hardhats": "helmet", "vests": "vest", "gloves": "glove", "boots": "boot", "goggles": "goggle"}[target]
            observed = sum(
                1 for person in people
                if any(_PPE_ALIASES[alias] & {str(e.get("class_name", "")).casefold() for e in evidence}
                       for item, evidence in person.get("observed_ppe", {}).items() if item == alias)
            )
            raw = sum(1 for item in detections if str(item.get("class_name", "")).casefold() in _PPE_ALIASES[alias])
            if people_with_ppe:
                observed_word = "person" if observed == 1 else "people"
                detection_word = f"{alias} {'detection' if raw == 1 else 'detections'}"
                if people:
                    summary["direct_answer"] = f"The detector associated {alias}s with {observed} unique {observed_word}. The model returned {raw} {detection_word}."
                else:
                    summary["direct_answer"] = f"The detector returned {raw} {detection_word}, but person-level association could not be established."
                return summary
            if people:
                detection_word = f"{alias} {'detection' if raw == 1 else 'detections'}"
                summary["direct_answer"] = f"The model returned {raw} {detection_word}. {observed} unique person(s) had an unambiguously associated detection."
            else:
                summary["direct_answer"] = f"The detector returned {raw} {target} detection(s), but person-level association could not be established."

    return summary
