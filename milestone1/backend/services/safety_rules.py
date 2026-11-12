import json
import math
import os
import re

DEFAULT_REQUIRED_ITEMS = ("helmet", "vest")
DEFAULT_PPE_CONFIDENCE = 0.70
DEFAULT_PERSON_CONFIDENCE = 0.40

POSITIVE_CLASSES = {
    "helmet": {"helmet", "hardhat"},
    "vest": {"vest"},
    "gloves": {"glove", "gloves"},
    "boots": {"boot", "boots"},
    "goggles": {"goggle", "goggles"},
}
NEGATIVE_CLASSES = {
    "helmet": {"no helmet", "no hardhat"},
    "vest": {"no vest"},
    "gloves": {"no glove", "no gloves"},
    "boots": {"no boot", "no boots"},
    "goggles": {"no goggle", "no goggles"},
}


class SafetyRuleConfigurationError(Exception):
    """A user-safe safety-rule configuration error."""


def _normalize_label(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()


def _configured_threshold(name: str, default: float) -> float:
    raw_value = os.environ.get(name)
    if raw_value is None:
        return default
    try:
        value = float(raw_value)
    except ValueError as error:
        raise SafetyRuleConfigurationError(f"{name} must be a number from 0 to 1.") from error
    if not math.isfinite(value) or not 0 <= value <= 1:
        raise SafetyRuleConfigurationError(f"{name} must be a number from 0 to 1.")
    return value


def load_rule_config() -> dict:
    raw_items = os.environ.get("VIGILANTAI_REQUIRED_PPE", ",".join(DEFAULT_REQUIRED_ITEMS))
    required_items = tuple(
        dict.fromkeys(item.strip().casefold() for item in raw_items.split(",") if item.strip())
    )
    if not required_items:
        raise SafetyRuleConfigurationError("VIGILANTAI_REQUIRED_PPE must name at least one PPE item.")

    unsupported = set(required_items) - POSITIVE_CLASSES.keys()
    if unsupported:
        raise SafetyRuleConfigurationError(
            "Unsupported PPE rule item(s): " + ", ".join(sorted(unsupported))
        )

    try:
        configured_weights = json.loads(os.environ.get("VIGILANTAI_PPE_WEIGHTS", "{}"))
    except json.JSONDecodeError as error:
        raise SafetyRuleConfigurationError("VIGILANTAI_PPE_WEIGHTS must be a JSON object.") from error
    if not isinstance(configured_weights, dict):
        raise SafetyRuleConfigurationError("VIGILANTAI_PPE_WEIGHTS must be a JSON object.")

    weights = {}
    for item in required_items:
        raw_weight = configured_weights.get(item, 1)
        if isinstance(raw_weight, bool):
            raise SafetyRuleConfigurationError(f"Weight for {item} must be a positive number.")
        try:
            weight = float(raw_weight)
        except (TypeError, ValueError) as error:
            raise SafetyRuleConfigurationError(f"Weight for {item} must be a positive number.") from error
        if not math.isfinite(weight) or weight <= 0:
            raise SafetyRuleConfigurationError(f"Weight for {item} must be a positive number.")
        weights[item] = weight

    return {
        "required_items": list(required_items),
        "weights": weights,
        "ppe_confidence_threshold": _configured_threshold(
            "VIGILANTAI_PPE_CONFIDENCE", DEFAULT_PPE_CONFIDENCE
        ),
        "person_confidence_threshold": _configured_threshold(
            "VIGILANTAI_PERSON_CONFIDENCE", DEFAULT_PERSON_CONFIDENCE
        ),
    }


def _box(detection: dict) -> tuple[float, float, float, float] | None:
    values = detection.get("bbox_xyxy")
    if not isinstance(values, (list, tuple)) or len(values) != 4:
        return None
    try:
        x1, y1, x2, y2 = (float(value) for value in values)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(value) for value in (x1, y1, x2, y2)) or x2 <= x1 or y2 <= y1:
        return None
    return x1, y1, x2, y2


def _confidence(detection: dict) -> float | None:
    try:
        value = float(detection.get("confidence"))
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and 0 <= value <= 1 else None


def _evidence(detection: dict) -> dict:
    return {
        "class_name": str(detection.get("class_name", "Unknown")),
        "confidence": _confidence(detection),
        "bbox_xyxy": list(detection["bbox_xyxy"]),
        "frame_index": detection.get("frame_index"),
    }


def evaluate_safety(detections: list[dict], media_type: str) -> dict:
    config = load_rule_config()
    result = {
        "status": "completed",
        "rules_configured": True,
        "score_label": "Configured PPE Assessment Score",
        "configured_required_items": list(config["required_items"]),
        "required_items": config["required_items"],
        "weights": config["weights"],
        "ppe_confidence_threshold": config["ppe_confidence_threshold"],
        "person_confidence_threshold": config["person_confidence_threshold"],
        "score_formula": "100 * sum(weight for present required items) / sum(weight for all required items); score is withheld unless every item has unambiguous evidence",
        "score_interpretation": "A score of 100% indicates that all currently configured required PPE items had unambiguous positive visual detections. It does not mean that every workplace or regulatory policy requirement was satisfied.",
        "risk_bands": {"low": "90-100", "moderate": "70-89.99", "high": "0-69.99"},
        "person_assessments": [],
        "violation_details": [],
        "unassigned_detection_count": 0,
        "message": None,
    }

    if media_type != "image":
        result.update(
            status="not_available",
            rules_configured=False,
            message="Person-level safety scoring for video is unavailable until video tracking is implemented.",
        )
        return result

    people = []
    for detection_index, detection in enumerate(detections):
        if _normalize_label(str(detection.get("class_name", ""))) != "person":
            continue
        confidence = _confidence(detection)
        box = _box(detection)
        if confidence is None or confidence < config["person_confidence_threshold"] or box is None:
            continue
        people.append({
            "person_id": f"person-{len(people) + 1}",
            "detection_index": detection_index,
            "bbox_xyxy": list(detection["bbox_xyxy"]),
            "confidence": confidence,
            "associated": {item: {"present": [], "missing": []} for item in config["required_items"]},
        })

    # Remove duplicate person detections based on high IoU overlap
    def _iou(box_a, box_b):
        x1 = max(box_a[0], box_b[0])
        y1 = max(box_a[1], box_b[1])
        x2 = min(box_a[2], box_b[2])
        y2 = min(box_a[3], box_b[3])
        inter_w = max(0.0, x2 - x1)
        inter_h = max(0.0, y2 - y1)
        inter = inter_w * inter_h
        area_a = (box_a[2] - box_a[0]) * (box_a[3] - box_a[1])
        area_b = (box_b[2] - box_b[0]) * (box_b[3] - box_b[1])
        union = area_a + area_b - inter
        return inter / union if union > 0 else 0.0

    merged_people = []
    for person in people:
        merged = False
        for existing in merged_people:
            iou_val = _iou(person["bbox_xyxy"], existing["bbox_xyxy"])
            if iou_val > 0.5:
                # Keep the detection with higher confidence as the representative
                if person["confidence"] > existing["confidence"]:
                    existing.update(person)
                merged = True
                break
        if not merged:
            merged_people.append(person)
    people = merged_people

    normalized_positive = {
        item: {_normalize_label(label) for label in labels}
        for item, labels in POSITIVE_CLASSES.items()
    }
    normalized_negative = {
        item: {_normalize_label(label) for label in labels}
        for item, labels in NEGATIVE_CLASSES.items()
    }

    for detection in detections:
        class_name = _normalize_label(str(detection.get("class_name", "")))
        if class_name == "person":
            continue
        confidence = _confidence(detection)
        item_box = _box(detection)
        if confidence is None or confidence < config["ppe_confidence_threshold"] or item_box is None:
            continue

        evidence_type = None
        item_name = None
        for item in config["required_items"]:
            if class_name in normalized_positive[item]:
                evidence_type, item_name = "present", item
                break
            if class_name in normalized_negative[item]:
                evidence_type, item_name = "missing", item
                break
        if evidence_type is None or item_name is None:
            continue

        center_x = (item_box[0] + item_box[2]) / 2
        center_y = (item_box[1] + item_box[3]) / 2
        candidates = []
        for person in people:
            person_box = _box({"bbox_xyxy": person["bbox_xyxy"]})
            if not person_box:
                continue
            # Determine if PPE center lies within person box and compute IoU
            contains_center = (person_box[0] <= center_x <= person_box[2] and person_box[1] <= center_y <= person_box[3])
            iou_val = _iou(item_box, person_box)
            # Collect potential candidates with metrics
            if contains_center or iou_val > 0.15:
                candidates.append((person, contains_center, iou_val))
        # Resolve the best matching person for this PPE detection
        selected = None
        # Prefer candidates where the PPE center is inside the person box
        containment = [c for c in candidates if c[1]]
        if len(containment) == 1:
            selected = containment[0][0]
        elif len(containment) > 1:
            # Choose the person with highest confidence among containment matches
            selected = max(containment, key=lambda c: c[0]["confidence"])[0]
        else:
            # No containment; fallback to IoU > 0.15
            iou_candidates = [c for c in candidates if c[2] > 0.15]
            if len(iou_candidates) == 1:
                selected = iou_candidates[0][0]
            elif len(iou_candidates) > 1:
                # Choose the person with highest confidence among IoU candidates
                selected = max(iou_candidates, key=lambda c: c[0]["confidence"])[0]
        if selected is None:
            result["unassigned_detection_count"] += 1
            continue
        selected["associated"][item_name][evidence_type].append(_evidence(detection))


    if not people:
        result["status"] = "insufficient_data"
        result["message"] = "No person detection met the configured confidence threshold with a valid bounding box."
        return result

    for person in people:
        assessed_items = []
        weighted_points = 0.0
        assessed_weight = 0.0
        all_items_assessed = True

        for item in config["required_items"]:
            signals = person["associated"][item]
            has_present = bool(signals["present"])
            has_missing = bool(signals["missing"])
            if has_present and has_missing:
                item_status = "conflicting_evidence"
                reason = "Both positive and explicit missing-PPE detections were associated; this item is not scored."
            elif has_present:
                item_status = "present"
                reason = "A PPE item detection met the configured confidence threshold and was uniquely associated with this person."
                weighted_points += config["weights"][item]
                assessed_weight += config["weights"][item]
            elif has_missing:
                item_status = "missing"
                reason = "An explicit no-PPE class detection met the configured confidence threshold and was uniquely associated with this person."
                assessed_weight += config["weights"][item]
                result["violation_details"].extend(
                    {
                        "person_id": person["person_id"],
                        "item": item,
                        "class_name": evidence["class_name"],
                        "confidence": evidence["confidence"],
                        "bbox_xyxy": evidence["bbox_xyxy"],
                        "frame_index": evidence["frame_index"],
                    }
                    for evidence in signals["missing"]
                )
            else:
                item_status = "insufficient_evidence"
                reason = "No uniquely associated high-confidence positive or explicit missing-PPE detection; absence is not treated as a violation."
                all_items_assessed = False

            assessed_items.append({
                "item": item,
                "status": item_status,
                "weight": config["weights"][item],
                "reason": reason,
                "positive_evidence": signals["present"],
                "negative_evidence": signals["missing"],
            })

        score = round(100 * weighted_points / assessed_weight, 1) if all_items_assessed and assessed_weight else None
        if score is None:
            risk_level = "insufficient_data"
            assessment_status = "insufficient_data"
        else:
            risk_level = "low" if score >= 90 else "moderate" if score >= 70 else "high"
            assessment_status = "scored"

        result["person_assessments"].append({
            "person_id": person["person_id"],
            "person_bbox_xyxy": person["bbox_xyxy"],
            "person_confidence": person["confidence"],
            "status": assessment_status,
            "score_label": "Configured PPE Assessment Score",
            "safety_score": score,
            "configured_items": list(config["required_items"]),
            "risk_level": risk_level,
            "assessed_items": assessed_items,
            "score_basis": "Image-local person index only; no identity tracking is performed.",
            "score_interpretation": (
                "A score of 100% indicates that all currently configured required PPE items had "
                "sufficient positive visual evidence, not that every workplace or regulatory policy requirement was satisfied."
            ),
        })

    result["message"] = (
        "Rule evaluation completed. A score is omitted for people with any required item lacking unambiguous evidence. "
        "A 100% score indicates all configured required items had sufficient positive evidence, not full policy satisfaction."
    )
    return result
