from contextlib import nullcontext
from types import SimpleNamespace

from backend import main
from backend.documind import vector_store


class FakeCollection:
    def __init__(self, name):
        self.name = name


class FakeClient:
    def __init__(self):
        self.collections = {"documind_chunks": FakeCollection("documind_chunks")}

    def create_collection(self, name, metadata):
        collection = FakeCollection(name)
        self.collections[name] = collection
        return collection

    def get_collection(self, name):
        return self.collections[name]


def test_shadow_collection_activation_persists_pointer_and_keeps_rollback_collection(monkeypatch, tmp_path):
    client = FakeClient()
    monkeypatch.setattr(vector_store, "_client", client)
    monkeypatch.setattr(vector_store, "_collection", client.collections["documind_chunks"])
    monkeypatch.setattr(vector_store, "_persist_dir", tmp_path)
    monkeypatch.setattr(vector_store, "_active_collection_name", "documind_chunks")

    name, shadow = vector_store.create_shadow_collection()
    with vector_store.use_collection(shadow):
        assert vector_store._ensure_ready() is shadow
    assert vector_store._ensure_ready() is client.collections["documind_chunks"]

    previous = vector_store.activate_collection(name)
    assert previous == "documind_chunks"
    assert vector_store.active_collection_name() == name
    assert (tmp_path / "active_collection.txt").read_text() == name
    assert "documind_chunks" in client.collections  # retained for rollback

    assert vector_store.activate_collection(previous) == name
    assert vector_store.active_collection_name() == "documind_chunks"


def test_failed_shadow_rebuild_does_not_switch_active_collection(monkeypatch):
    monkeypatch.setattr(main, "ensure_vector_store_ready", lambda: None)
    monkeypatch.setattr(main, "list_document_records", lambda owner_uid: [{"stored_name": "doc-1.pdf"}])
    monkeypatch.setattr(main, "active_collection_name", lambda: "documind_chunks")
    monkeypatch.setattr(main, "create_shadow_collection", lambda: ("documind_chunks_rebuild_012345abcdef", object()))
    monkeypatch.setattr(main, "use_collection", lambda _collection: nullcontext())
    monkeypatch.setattr(main, "index_document", lambda *_args, **_kwargs: (_ for _ in ()).throw(Exception("embedding failed")))
    monkeypatch.setattr(main, "indexed_doc_ids", lambda owner_uid: set())
    monkeypatch.setattr(main, "total_chunks", lambda owner_uid: 0)
    monkeypatch.setattr(main, "activate_collection", lambda name: (_ for _ in ()).throw(AssertionError("must not promote")))
    monkeypatch.setattr(main, "update_document_index_state", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must not update statuses")))
    request = SimpleNamespace(state=SimpleNamespace(user={"uid": "user-1", "role": "user"}))

    result = main.rebuild_knowledge_index(main.RebuildIndexRequest(confirmed=True), request)

    assert result["promoted"] is False
    assert result["active_collection"] == "documind_chunks"
    assert result["rollback_collection"] is None
    assert result["failed_count"] == 1


def test_validated_shadow_rebuild_promotes_and_returns_rollback_target(monkeypatch):
    shadow = "documind_chunks_rebuild_012345abcdef"
    monkeypatch.setattr(main, "ensure_vector_store_ready", lambda: None)
    monkeypatch.setattr(main, "list_document_records", lambda owner_uid: [{"stored_name": "doc-1.pdf", "owner_uid": "user-1"}])
    monkeypatch.setattr(main, "active_collection_name", lambda: "documind_chunks")
    monkeypatch.setattr(main, "create_shadow_collection", lambda: (shadow, object()))
    monkeypatch.setattr(main, "use_collection", lambda _collection: nullcontext())
    monkeypatch.setattr(main, "index_document", lambda *_args, **_kwargs: {"chunk_count": 3, "embedding_model": "test-model", "indexed_at": "now"})
    monkeypatch.setattr(main, "indexed_doc_ids", lambda owner_uid: {"doc-1"})
    monkeypatch.setattr(main, "total_chunks", lambda owner_uid: 3)
    activated = []
    updated = []
    monkeypatch.setattr(main, "activate_collection", lambda name: activated.append(name) or "documind_chunks")
    monkeypatch.setattr(main, "update_document_index_state", lambda name, **state: updated.append((name, state)))
    request = SimpleNamespace(state=SimpleNamespace(user={"uid": "user-1", "role": "user"}))

    result = main.rebuild_knowledge_index(main.RebuildIndexRequest(confirmed=True), request)

    assert result["promoted"] is True
    assert result["active_collection"] == shadow
    assert result["rollback_collection"] == "documind_chunks"
    assert result["shadow_chunk_count"] == 3
    assert activated == [shadow]
    assert updated[0][0] == "doc-1.pdf"
    assert updated[0][1]["owner_uid"] == "user-1"
