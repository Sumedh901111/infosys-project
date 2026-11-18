from backend.rag.citations import validate_grounded_answer


def test_validator_keeps_supported_claim_and_only_used_source():
    sources = [
        {"citation": "S1", "text": "Stop the machine, isolate all energy sources, and verify zero energy."},
        {"citation": "S2", "text": "Safety glasses are required in the workshop."},
    ]
    result = validate_grounded_answer(
        "Stop the machine and isolate all energy sources [S1].", sources
    )
    assert result["answer"] == "Stop the machine and isolate all energy sources [S1]."
    assert [source["citation"] for source in result["sources"]] == ["S1"]


def test_validator_attaches_a_citation_only_after_direct_passage_match():
    sources = [
        {"citation": "S1", "text": "Stop the machine and isolate all energy sources before maintenance."},
        {"citation": "S2", "text": "Safety glasses are required in the workshop."},
    ]
    result = validate_grounded_answer(
        "Stop the machine and isolate all energy sources before maintenance.", sources
    )
    assert result["answer"] == "Stop the machine and isolate all energy sources before maintenance [S1]."
    assert [source["citation"] for source in result["sources"]] == ["S1"]


def test_validator_removes_uncited_unsupported_and_invalid_citation_claims():
    sources = [{"citation": "S1", "text": "Wear a face shield when welding."}]
    result = validate_grounded_answer(
        "Wear a face shield when welding [S1]. Everyone must wear steel boots [S8].", sources
    )
    assert "face shield" in result["answer"]
    assert "steel boots" not in result["answer"]
    assert result["invalid_citations_removed"] == ["S8"]
    assert result["unsupported_claims_removed"] == 1


def test_validator_does_not_turn_conditional_ppe_into_universal_requirement():
    sources = [{"citation": "S1", "text": "A face shield is required when welding in the fabrication area."}]
    result = validate_grounded_answer(
        "A face shield is required for every worker [S1].", sources
    )
    assert "for every worker" not in result["answer"]
    assert result["sources"] == []


def test_validator_explicitly_allows_insufficient_evidence_response():
    result = validate_grounded_answer(
        "The retrieved documents do not provide enough information to determine the answer.", [],
    )
    assert "do not provide enough information" in result["answer"]


def test_validator_does_not_strengthen_recommendations_into_requirements():
    sources = [{"citation": "S1", "text": "Safety boots should be worn in the workshop."}]
    result = validate_grounded_answer(
        "Safety boots are mandatory in the workshop [S1].", sources
    )
    assert result["sources"] == []
    assert "mandatory" not in result["answer"]


def test_visual_answer_count_claim_must_match_detector_summary():
    visual_evidence = {
        "detections": [{"class_name": "person"}, {"class_name": "helmet"}],
        "visual_summary": {
            "unique_person_count": 1,
            "detected_class_counts": {"person": 1, "helmet": 1},
            "person_assessments": [],
        },
    }
    result = validate_grounded_answer(
        "### 1. Visual Evidence\n2 people were detected.\n1 helmet was detected.",
        [],
        visual_evidence=visual_evidence,
    )
    assert "2 people" not in result["answer"]
    assert "1 helmet was detected." in result["answer"]

