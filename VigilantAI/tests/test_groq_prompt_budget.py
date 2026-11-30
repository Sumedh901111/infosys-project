import logging
from types import SimpleNamespace

import pytest

from backend.rag import generator
from backend.rag.workflow import _answer, _validate, build_safety_workflow


def _passages(count=5):
    return "\n\n".join(
        f"[S{i}] Safety-{i}.pdf, page {i}, section PPE\nZone relevance: zone_match\nPassage:\n"
        f"Workers must wear helmets. If welding, workers must wear a face shield. "
        f"This condition applies only while welding. Citation source {i}."
        for i in range(1, count + 1)
    )


def _response(text="Grounded answer [S1].", prompt_tokens=1_000):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=text), finish_reason="stop")],
        usage=SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=25, total_tokens=prompt_tokens + 25),
    )


def test_five_passages_pack_top_three_and_stay_below_reserved_budget(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="backend.rag.generator")
    captured = {}

    def create(**kwargs):
        captured.update(kwargs)
        return _response()

    monkeypatch.setattr(generator.client.chat.completions, "create", create)
    answer = generator.generate_visual_policy_answer(
        "What PPE is required?",
        {"detected_class_summary": {"helmet": 1}, "detections": [{"class_name": "helmet", "confidence": .9}],
         "visual_summary": {"direct_answer": "One helmet was detected."},
         "safety_assessment": {"person_assessments": []}},
        _passages(5),
    )
    assert answer.startswith("Grounded answer")
    prompt = "\n".join(item["content"] for item in captured["messages"])
    assert "[S1]" in prompt and "[S2]" in prompt and "[S3]" in prompt
    assert "[S4]" not in prompt and "[S5]" not in prompt
    assert "If welding, workers must wear a face shield" in prompt
    assert captured["max_completion_tokens"] == generator.MAX_COMPLETION_TOKENS
    assert "Groq prompt token diagnostics" in caplog.text
    assert "reserved_request_tokens" in caplog.text
    assert "Citation source 1" not in caplog.text
    assert "detected_class_summary" not in prompt
    assert '"class_name"' not in prompt
    _, budget = generator._build_messages(
        system_prompt=generator.VISUAL_SYSTEM, question="What PPE is required?",
        context=_passages(5), visual_evidence={"visual_summary": {"direct_answer": "One person."}},
        input_budget=generator.MAX_INPUT_TOKENS, max_passages=generator.MAX_CONTEXT_PASSAGES,
    )
    assert budget["input_tokens_upper_bound"] <= generator.MAX_INPUT_TOKENS
    assert budget["input_tokens_upper_bound"] + generator.MAX_COMPLETION_TOKENS < 8_000


def test_legacy_search_context_is_also_split_and_keeps_source_ids():
    legacy = "\n\n".join(
        f"Source ID: [S{i}]\nSource: Safety-{i}.pdf, page {i}\nPassage:\nRule {i}."
        for i in range(1, 6)
    )
    messages, budget = generator._build_messages(
        system_prompt=generator.DOCUMENT_SYSTEM, question="What rule?", context=legacy,
        visual_evidence=None, input_budget=generator.MAX_INPUT_TOKENS,
        max_passages=generator.MAX_CONTEXT_PASSAGES,
    )
    content = messages[1]["content"]
    assert "[S1]" in content and "[S2]" in content and "[S3]" in content
    assert "[S4]" not in content and "[S5]" not in content
    assert budget["selected_source_ids"] == ["S1", "S2", "S3"]


def test_413_retries_once_with_smaller_context(monkeypatch):
    calls = []

    class PayloadTooLarge(Exception):
        status_code = 413

    def create(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            raise PayloadTooLarge("request entity too large")
        return _response()

    monkeypatch.setattr(generator.client.chat.completions, "create", create)
    assert generator.generate_answer("What PPE is required?", _passages()).startswith("Grounded")
    assert len(calls) == 2
    assert calls[0]["max_completion_tokens"] == 1_100
    assert calls[1]["max_completion_tokens"] == generator.RETRY_COMPLETION_TOKENS == 1_100
    second_prompt = "\n".join(item["content"] for item in calls[1]["messages"])
    assert "[S1]" in second_prompt and "[S2]" in second_prompt
    assert "[S3]" not in second_prompt


def test_429_retries_only_for_tpm_and_only_once(monkeypatch):
    class RateLimited(Exception):
        status_code = 429

    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        raise RateLimited("request rate limit exceeded")

    monkeypatch.setattr(generator.client.chat.completions, "create", create)
    with pytest.raises(generator.GroqGenerationError) as error:
        generator.generate_answer("Question?", _passages())
    assert error.value.status_code == 429
    assert len(calls) == 1

    calls.clear()

    def tpm_create(**kwargs):
        calls.append(kwargs)
        raise RateLimited("Limit 8000 tokens per minute; request tokens 15018")

    monkeypatch.setattr(generator.client.chat.completions, "create", tpm_create)
    with pytest.raises(generator.GroqGenerationError) as error:
        generator.generate_answer("Question?", _passages())
    assert error.value.status_code == 429
    assert len(calls) == 2


def test_generation_failure_preserves_visual_and_retrieved_evidence():
    sources = [{"citation": "S1", "text": "Wear a helmet."}]

    def fail(*_args):
        raise generator.GroqGenerationError("AI answer service is rate-limited.", status_code=429)

    result = _answer(
        {"query": "What PPE?", "image_path": "/tmp/image.jpg", "visual_evidence": {"detections": []},
         "sources": sources, "retrieved_sources": sources, "context": "[S1] policy"},
        fail, fail,
    )
    checked = _validate({**result, "sources": sources, "retrieved_sources": sources,
                         "visual_evidence": {"detections": []}})
    assert checked["answer"] == ""
    assert checked["generation_status"] == "failed"
    assert checked["validation"]["status"] == "generation_failed"
    assert checked["retrieved_sources"] == sources
    assert checked["generation_error"]


def test_truncated_completion_retries_once_then_fails_explicitly(monkeypatch):
    calls = []
    truncated = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="Partial answer."), finish_reason="length")],
        usage=SimpleNamespace(prompt_tokens=400, completion_tokens=1100, total_tokens=1500),
    )
    monkeypatch.setattr(generator.client.chat.completions, "create", lambda **kwargs: calls.append(kwargs) or truncated)
    with pytest.raises(generator.GroqGenerationError, match="token limit"):
        generator.generate_answer("Question?", _passages())
    assert len(calls) == 2


def test_image_policy_graph_keeps_five_retrieved_sources_but_prompts_top_three(monkeypatch):
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        return _response("Workers must wear helmets [S1].")

    monkeypatch.setattr(generator.client.chat.completions, "create", create)
    hits = [
        {"chunk_id": f"c{i}", "source": f"Safety-{i}.pdf", "page": i,
         "text": f"Workers must wear helmets. If welding, wear a face shield. Source number {i}.",
         "similarity": 0.9 - i / 100}
        for i in range(1, 6)
    ]

    def answer(state):
        text = generator.generate_visual_policy_answer(
            state["query"], state.get("visual_evidence", {}), state.get("context", ""),
        )
        return {"answer": text, "generation_status": "completed", "prompt_source_ids": text.source_ids,
                "executed_nodes": {"answer_generation"}}

    graph = build_safety_workflow(services={
        "inspect": lambda _state: {
            "detections": [{"class_name": "helmet", "confidence": .9}],
            "visual_evidence": {"detections": [{"class_name": "helmet", "confidence": .9}],
                                "visual_summary": {"direct_answer": "One helmet detected."}},
            "safety_assessment": {"status": "completed", "person_assessments": []},
            "executed_nodes": {"visual_detection"},
        },
        "retrieve": lambda _state: {"hits": hits, "executed_nodes": {"document_retrieval"}},
        "answer": answer,
    })
    result = graph.invoke({
        "query": "What policy applies to welding?", "image_path": "/tmp/worksite.jpg",
        "media_type": "image", "owner_uid": "user-1", "top_k": 5,
    })
    assert result["workflow"] == "image_and_documents"
    assert "visual_detection" in result["execution"]
    assert "document_retrieval" in result["execution"]
    assert len(result["retrieved_sources"]) == 5
    prompt = "\n".join(item["content"] for item in calls[0]["messages"])
    assert "[S1]" in prompt and "[S2]" in prompt and "[S3]" in prompt
    assert "[S4]" not in prompt and "[S5]" not in prompt
    assert result["prompt_source_ids"] == ["S1", "S2", "S3"]
