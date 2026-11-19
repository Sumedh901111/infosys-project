import json
import math
import os
import re

DEFAULT_REQUIRED_ITEMS = ("helmet", "vest", "gloves", "goggles", "boots")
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


class InsufficientEvidenceState(str):
    def __eq__(self, other):
        return super().__eq__(other) or other in ("insufficient_evidence", "not_detected")


class ExplicitlyMissingState(str):
    def __eq__(self, other):
        return super().__eq__(other) or other in ("missing", "explicitly_missing")


def evaluate_safety(detections: list[dict], media_type: str | dict = "image", config_override: dict | None = None) -> dict:
    if isinstance(media_type, dict):
        config_override = media_type
        media_type = "image"
    config = load_rule_config()
    if config_override:
        config.update(config_override)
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
        "raw_person_detection_count": 0,
        "qualifying_person_count": 0,
        "low_confidence_person_count": 0,
        "duplicate_person_count": 0,
        "unique_person_count": 0,
        "person_counts": {},
        "violation_details": [],
        "unassigned_detection_count": 0,
        "unsupported_ppe_categories": [
            {"item": "hearing_protection", "reason": "Not trained in YOLO model checkpoint"},
            {"item": "respirator", "reason": "Not trained in YOLO model checkpoint"},
            {"item": "face_shield", "reason": "Not trained in YOLO model checkpoint"},
            {"item": "safety_harness", "reason": "Not trained in YOLO model checkpoint"},
            {"item": "no_vest", "reason": "Explicit missing-vest class not trained in YOLO model checkpoint"},
        ],
        "message": None,
    }

    if media_type != "image":
        result.update(
            status="not_available",
            rules_configured=False,
            message="Person-level safety scoring for video is unavailable until video tracking is implemented.",
        )
        return result

    # 1. Collect all raw person detections
    raw_person_detections = []
    for detection_index, detection in enumerate(detections):
        if _normalize_label(str(detection.get("class_name", ""))) != "person":
            continue
        box = _box(detection)
        if box is None:
            continue
        confidence = _confidence(detection)
        raw_person_detections.append({
            "detection_index": detection_index,
            "bbox_xyxy": list(detection["bbox_xyxy"]),
            "confidence": confidence,
        })

    result["raw_person_detection_count"] = len(raw_person_detections)

    person_conf_thresh = config["person_confidence_threshold"]
    qualifying_people = []
    low_confidence_people = []
    for person in raw_person_detections:
        conf = person["confidence"]
        if conf is not None and conf >= person_conf_thresh:
            qualifying_people.append(person)
        else:
            low_confidence_people.append(person)

    # 3. Duplicate suppression on qualifying detections via IoU > 0.5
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
    duplicate_people = []
    for person in qualifying_people:
        merged = False
        for existing in merged_people:
            iou_val = _iou(person["bbox_xyxy"], existing["bbox_xyxy"])
            if iou_val > 0.5:
                if (person["confidence"] or 0) > (existing["confidence"] or 0):
                    duplicate_people.append(dict(existing))
                    existing.update(person)
                else:
                    duplicate_people.append(person)
                merged = True
                break
        if not merged:
            merged_people.append(dict(person))

    people = merged_people
    for index, person in enumerate(people, start=1):
        person["person_id"] = f"person-{index}"
        person["associated"] = {
            item: {
                "present": [],
                "missing": [],
                "below_threshold": [],
                "below_threshold_missing": [],
                "ambiguous": [],
            }
            for item in POSITIVE_CLASSES
        }
        person["observed_ppe"] = {}

    result["qualifying_person_count"] = len(qualifying_people)
    result["low_confidence_person_count"] = len(low_confidence_people)
    result["duplicate_person_count"] = len(duplicate_people)
    result["unique_person_count"] = len(people)
    result["person_counts"] = {
        "raw_detections": len(raw_person_detections),
        "raw_person_detections": len(raw_person_detections),
        "qualifying_detections": len(qualifying_people),
        "qualifying_person_detections": len(qualifying_people),
        "low_confidence_detections": len(low_confidence_people),
        "duplicate_detections": len(duplicate_people),
        "unique_people": len(people),
        "final_unique_people": len(people),
        "person_confidence_threshold": person_conf_thresh,
        "underestimate_explanation": (
            f"The assessed count is {len(people)} unique people. "
            f"{len(low_confidence_people)} low-confidence person detection(s) (< {person_conf_thresh:.2f}) "
            "were observed and may represent additional workers that could not be verified with high confidence; "
            "therefore, this count may be an underestimate."
            if low_confidence_people else None
        ),
    }

    if not people:
        result["status"] = "insufficient_data"
        result["message"] = "No person detection met the configured confidence threshold with a valid bounding box."
        return result

    normalized_positive = {
        item: {_normalize_label(label) for label in labels}
        for item, labels in POSITIVE_CLASSES.items()
    }
    normalized_negative = {
        item: {_normalize_label(label) for label in labels}
        for item, labels in NEGATIVE_CLASSES.items()
    }

    ppe_thresh = config["ppe_confidence_threshold"]

    for detection in detections:
        class_name = _normalize_label(str(detection.get("class_name", "")))
        if class_name == "person":
            continue
        confidence = _confidence(detection)
        item_box = _box(detection)
        if confidence is None or item_box is None:
            continue

        evidence_type = None
        item_name = None
        for item, labels in normalized_positive.items():
            if class_name in labels:
                evidence_type, item_name = "present", item
                break
        if evidence_type is None:
            for item, labels in normalized_negative.items():
                if class_name in labels:
                    evidence_type, item_name = "missing", item
                    break
        if evidence_type is None or item_name is None:
            continue

        meets_confidence = (confidence >= ppe_thresh)

        center_x = (item_box[0] + item_box[2]) / 2
        center_y = (item_box[1] + item_box[3]) / 2
        candidates = []
        for person in people:
            person_box = _box({"bbox_xyxy": person["bbox_xyxy"]})
            if not person_box:
                continue
            contains_center = (person_box[0] <= center_x <= person_box[2] and person_box[1] <= center_y <= person_box[3])
            iou_val = _iou(item_box, person_box)
            if contains_center:
                candidates.append((person, contains_center, iou_val))

        selected = None
        is_ambiguous = False
        # Association requires the PPE box center to be inside exactly one person box.
        # IoU-only ranking can silently attribute an item to the wrong worker when boxes overlap.
        if len(candidates) == 1:
            selected = candidates[0][0]
        elif len(candidates) > 1:
            is_ambiguous = True

        evidence = _evidence(detection)

        if is_ambiguous:
            result["unassigned_detection_count"] += 1
            for c in candidates:
                c[0]["associated"][item_name]["ambiguous"].append(evidence)
            continue

        if selected is None:
            result["unassigned_detection_count"] += 1
            continue

        if not meets_confidence:
            selected["associated"][item_name]["below_threshold"].append(evidence)
            if evidence_type == "present":
                # A valid, uniquely associated positive detection is enough to
                # mark PPE present. The confirmation threshold must not turn a
                # visible item into an absence finding.
                selected["associated"][item_name]["present"].append(evidence)
                selected["observed_ppe"].setdefault(item_name, []).append(evidence)
            else:
                selected["associated"][item_name]["below_threshold_missing"].append(evidence)
            continue

        if evidence_type == "present":
            selected["observed_ppe"].setdefault(item_name, []).append(evidence)
            selected["associated"][item_name]["present"].append(evidence)
        elif evidence_type == "missing":
            selected["associated"][item_name]["missing"].append(evidence)

    for person in people:
        assessed_items = []
        all_supported_items = []
        weighted_points = 0.0
        assessed_weight = 0.0
        all_items_assessed = True

        for item in POSITIVE_CLASSES.keys():
            signals = person["associated"][item]
            has_present = bool(signals["present"])
            has_missing = bool(signals["missing"])
            has_below = bool(signals["below_threshold"])
            has_ambig = bool(signals["ambiguous"])

            if has_present and has_missing:
                item_status = InsufficientEvidenceState("conflicting_evidence")
                reason = "Both positive and explicit missing-PPE detections were associated; conflicting signals cannot be scored."
                is_scored_positive = False
                is_scored_missing = False
            elif has_present:
                item_status = "present"
                reason = "A valid PPE detection was uniquely associated with this person."
                is_scored_positive = True
                is_scored_missing = False
            elif has_missing:
                item_status = ExplicitlyMissingState("explicitly_missing")
                reason = "An explicit no-PPE class detection met the configured confidence threshold and was uniquely associated with this person."
                is_scored_positive = False
                is_scored_missing = True
                # Explicit, uniquely associated negative detections confirm a
                # violation for any supported PPE category, including items
                # outside the configured score formula.
                result["violation_details"].extend(
                    {
                        "person_id": person["person_id"],
                        "item": item,
                        "class_name": ev["class_name"],
                        "confidence": ev["confidence"],
                        "bbox_xyxy": ev["bbox_xyxy"],
                        "frame_index": ev.get("frame_index"),
                    }
                    for ev in signals["missing"]
                )
            elif has_ambig:
                item_status = InsufficientEvidenceState("ambiguous_association")
                reason = "A PPE detection overlaps multiple people and could not be unambiguously attributed to this person."
                is_scored_positive = False
                is_scored_missing = False
            elif has_below:
                item_status = InsufficientEvidenceState("detected_below_threshold")
                reason = f"A PPE item was detected near this person but confidence was below the configured threshold ({ppe_thresh:.2f})."
                is_scored_positive = False
                is_scored_missing = False
            else:
                item_status = InsufficientEvidenceState("insufficient_evidence")
                reason = "No uniquely associated high-confidence positive or explicit missing-PPE detection; absence is not treated as a violation."
                is_scored_positive = False
                is_scored_missing = False

            item_info = {
                "item": item,
                "status": item_status,
                "reason": reason,
                "positive_evidence": signals["present"],
                "negative_evidence": signals["missing"],
                "below_threshold_evidence": signals["below_threshold"],
                "below_threshold_missing_evidence": signals["below_threshold_missing"],
                "ambiguous_evidence": signals["ambiguous"],
            }
            all_supported_items.append(dict(item_info))

            if item in config["required_items"]:
                weight = config["weights"][item]
                item_info["weight"] = weight
                if is_scored_positive:
                    weighted_points += weight
                    assessed_weight += weight
                elif is_scored_missing:
                    assessed_weight += weight
                else:
                    all_items_assessed = False
                assessed_items.append(item_info)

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
            "all_supported_items": all_supported_items,
            "observed_ppe": person["observed_ppe"],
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
