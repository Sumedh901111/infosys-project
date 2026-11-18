from backend.documind import vector_store


FABRICATION_PASSAGE = (
    "Workers entering the fabrication zone must wear a safety helmet, safety glasses, "
    "a high-visibility vest and protective footwear. Hearing protection is mandatory "
    "inside marked high-noise areas. Cut-resistant gloves are required when handling "
    "sharp sheet metal. Gloves must not be worn near exposed rotating shafts or drill "
    "presses where entanglement is possible."
)


def _matches(metadata, where):
    if not where:
        return True
    if "$and" in where:
        return all(_matches(metadata, clause) for clause in where["$and"])
    return all(metadata.get(key) == value for key, value in where.items())


class FakeCollection:
    def __init__(self, entries):
        self.entries = entries

    def count(self, where=None):
        return sum(_matches(entry["metadata"], where) for entry in self.entries)

    def query(self, **kwargs):
        selected = [entry for entry in self.entries if _matches(entry["metadata"], kwargs.get("where"))]
        selected.sort(key=lambda entry: entry["distance"])
        selected = selected[:kwargs["n_results"]]
        return {
            "ids": [[entry["id"] for entry in selected]],
            "documents": [[entry["text"] for entry in selected]],
            "metadatas": [[entry["metadata"] for entry in selected]],
            "distances": [[entry["distance"] for entry in selected]],
        }


def _entry(identifier, text, *, owner="worker-a", repository="repo-fabrication", category="Inspection Reports", distance=0.18):
    return {
        "id": identifier,
        "text": text,
        "distance": distance,
        "metadata": {
            "doc_id": "fabrication-report",
            "chunk_id": identifier,
            "stored_name": "a1b2c3.pdf",
            "original_filename": "VigilantAI_Document_Intelligence_Test_Report.pdf",
            "filename": "VigilantAI_Document_Intelligence_Test_Report.pdf",
            "file_type": "PDF",
            "owner_uid": owner,
            "repository_id": repository,
            "category": category,
            "page": 4,
            "section_heading": "Personal Protective Equipment",
            "chunk_index": 3,
        },
    }


def _install_entries(monkeypatch, entries):
    collection = FakeCollection(entries)
    monkeypatch.setattr(vector_store, "_ensure_ready", lambda: collection)


def test_fabrication_zone_ppe_retrieval_with_all_repositories_and_categories(monkeypatch):
    _install_entries(monkeypatch, [
        _entry("target", FABRICATION_PASSAGE),
        _entry("other-repository", "Document control and revision history.", repository="repo-other", distance=0.8),
        _entry("other-user", FABRICATION_PASSAGE, owner="worker-b", distance=0.1),
    ])
    hits = vector_store.search(
        [0.1], top_k=5, owner_uid="worker-a", query_text="What PPE is mandatory for workers in the fabrication zone?",
    )
    assert len(hits) == 1
    assert hits[0]["chunk_id"] == "target"
    assert hits[0]["original_filename"] == "VigilantAI_Document_Intelligence_Test_Report.pdf"
    assert hits[0]["page"] == 4
    assert "safety helmet" in hits[0]["text"]


def test_fabrication_zone_ppe_retrieval_with_specific_repository(monkeypatch):
    _install_entries(monkeypatch, [
        _entry("target", FABRICATION_PASSAGE),
        _entry("other-repository", FABRICATION_PASSAGE, repository="repo-other", distance=0.1),
    ])
    hits = vector_store.search(
        [0.1], top_k=5, owner_uid="worker-a", repository_id="repo-fabrication",
        category="Inspection Reports", query_text="What PPE is mandatory in the fabrication zone?",
    )
    assert [hit["chunk_id"] for hit in hits] == ["target"]


def test_empty_retrieval_logs_similarity_reason_when_documents_are_unrelated(monkeypatch, caplog):
    caplog.set_level("INFO")
    _install_entries(monkeypatch, [
        _entry("unrelated", "This document describes cafeteria meal schedules.", distance=0.95),
    ])
    hits = vector_store.search([0.1], top_k=5, owner_uid="worker-a", query_text="fabrication PPE")
    assert hits == []
    assert "chunks_before_filter=1" in caplog.text
    assert "chunks_after_owner_filter=1" in caplog.text
    assert "no_chunks_above_similarity_threshold" in caplog.text


def test_owner_filter_excludes_other_users_even_when_their_match_scores_higher(monkeypatch):
    _install_entries(monkeypatch, [
        _entry("authorized", FABRICATION_PASSAGE, owner="worker-a", distance=0.2),
        _entry("foreign", FABRICATION_PASSAGE, owner="worker-b", distance=0.05),
    ])
    hits = vector_store.search(
        [0.1], top_k=5, owner_uid="worker-a", query_text="fabrication PPE requirements",
    )
    assert [hit["chunk_id"] for hit in hits] == ["authorized"]


def test_source_type_filter_excludes_inspection_reports_from_policy_results(monkeypatch):
    _install_entries(monkeypatch, [
        _entry("inspection", FABRICATION_PASSAGE, category="Inspection Reports"),
        _entry("policy", FABRICATION_PASSAGE, category="Safety Manuals", distance=0.2),
    ])
    hits = vector_store.search(
        [0.1], top_k=5, owner_uid="worker-a", source_type="authoritative_safety",
        query_text="What PPE is required in the fabrication zone?",
    )
    assert [hit["chunk_id"] for hit in hits] == ["policy"]
    assert hits[0]["source_type"] == "authoritative_safety"

