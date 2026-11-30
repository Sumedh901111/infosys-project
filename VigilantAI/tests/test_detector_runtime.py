from __future__ import annotations

import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from backend.services import detector


MODEL_NAMES = {
    0: "helmet", 1: "gloves", 2: "vest", 3: "boots", 4: "goggles",
    5: "none", 6: "Person", 7: "no_helmet", 8: "no_goggle",
    9: "no_gloves", 10: "no_boots",
}


@pytest.fixture
def clean_detector(monkeypatch, tmp_path):
    checkpoint = tmp_path / "best.pt"
    checkpoint.write_bytes(b"test checkpoint marker")
    monkeypatch.setenv("PPE_MODEL_PATH", str(checkpoint))
    monkeypatch.delenv("PPE_CLASS_NAMES", raising=False)
    monkeypatch.setattr(detector, "_model", None)
    monkeypatch.setattr(detector, "_model_key", None)
    monkeypatch.setattr(detector, "_model_classes", ())
    monkeypatch.setattr(detector, "_selected_class_ids", ())
    monkeypatch.setattr(detector, "_last_load_error", None)
    monkeypatch.setattr(detector, "_model_loading", False)
    monkeypatch.setattr(detector.importlib.util, "find_spec", lambda _name: object())
    return checkpoint


def install_fake_ultralytics(monkeypatch, model_factory):
    ultralytics = ModuleType("ultralytics")
    ultralytics.__version__ = "test-version"
    ultralytics.YOLO = model_factory
    torch = ModuleType("torch")
    torch.__version__ = "test-version"
    monkeypatch.setitem(sys.modules, "ultralytics", ultralytics)
    monkeypatch.setitem(sys.modules, "torch", torch)


def test_status_is_lightweight_and_does_not_load_checkpoint(clean_detector, monkeypatch):
    def unexpected_load():
        raise AssertionError("status check must not initialize YOLO")

    monkeypatch.setattr(detector, "_load_model", unexpected_load)
    status = detector.detector_status()
    assert status["state"] == "unavailable"
    assert status["configured"] is True
    assert status["available"] is False


def test_api_health_does_not_trigger_model_initialization(clean_detector, monkeypatch):
    from backend import main

    def unexpected_load():
        raise AssertionError("API health check must not initialize YOLO")

    monkeypatch.setattr(detector, "_load_model", unexpected_load)
    health = main.health()
    assert health["detection"]["state"] == "unavailable"


def test_upload_inference_when_checkpoint_is_missing_fails_without_loading(monkeypatch, tmp_path):
    monkeypatch.setenv("PPE_MODEL_PATH", str(tmp_path / "missing.pt"))
    with pytest.raises(detector.DetectorError, match="checkpoint is missing"):
        detector.run_ppe_inference(tmp_path / "image.jpg", "image")


def test_missing_checkpoint_is_reported_without_disclosing_path(monkeypatch, tmp_path):
    missing_path = tmp_path / "private" / "missing-best.pt"
    monkeypatch.setenv("PPE_MODEL_PATH", str(missing_path))
    status = detector.detector_status()
    assert status["state"] == "unavailable"
    assert str(tmp_path) not in status["message"]


def test_successful_initialization_is_singleton_and_reports_ready(clean_detector, monkeypatch):
    calls = []

    class FakeModel:
        names = MODEL_NAMES

    def load_model(path):
        calls.append(path)
        return FakeModel()

    install_fake_ultralytics(monkeypatch, load_model)
    model = detector._load_model()
    assert detector._load_model() is model
    assert len(calls) == 1
    assert detector.detector_status()["state"] == "ready"
    assert detector.detector_status()["available"] is True


def test_concurrent_initialization_loads_only_one_model(clean_detector, monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    calls = []

    class FakeModel:
        names = MODEL_NAMES

    def load_model(path):
        calls.append(path)
        entered.set()
        assert release.wait(timeout=5)
        return FakeModel()

    install_fake_ultralytics(monkeypatch, load_model)
    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = [executor.submit(detector._load_model) for _ in range(4)]
        assert entered.wait(timeout=5)
        assert detector.detector_status()["state"] == "loading"
        time.sleep(0.03)
        release.set()
        models = [future.result(timeout=5) for future in futures]

    assert len(calls) == 1
    assert all(model is models[0] for model in models)


def test_failed_initialization_is_cached_until_checkpoint_changes(clean_detector, monkeypatch):
    calls = []

    def fail_load(_path):
        calls.append(True)
        raise ValueError("corrupt checkpoint")

    install_fake_ultralytics(monkeypatch, fail_load)
    with pytest.raises(detector.DetectorError, match="could not be loaded"):
        detector._load_model()
    assert detector.detector_status()["state"] == "error"
    with pytest.raises(detector.DetectorError, match="could not be loaded"):
        detector._load_model()
    assert calls == [True]


def test_runtime_checkpoint_change_requires_restart_instead_of_second_model(clean_detector, monkeypatch):
    calls = []

    class FakeModel:
        names = MODEL_NAMES

    install_fake_ultralytics(monkeypatch, lambda path: calls.append(path) or FakeModel())
    detector._load_model()
    monkeypatch.setenv("PPE_CLASS_NAMES", "helmet")
    with pytest.raises(detector.DetectorError, match="Restart the service"):
        detector._load_model()
    assert len(calls) == 1


def test_predictor_request_buffers_are_released_without_replacing_model_state():
    predictor = SimpleNamespace(
        results=[object()], batch=(object(),), dataset=object(), _sources={"image": object()}
    )
    weights = object()
    model = SimpleNamespace(predictor=predictor, model=weights)

    detector._release_predictor_request_state(model)

    assert predictor.results == []
    assert predictor.batch is None
    assert predictor.dataset is None
    assert predictor._sources == {}
    assert model.model is weights


def test_inference_error_is_controlled_and_memory_checkpoints_are_logged(monkeypatch, tmp_path, caplog):
    class BrokenModel:
        def predict(self, **_kwargs):
            raise RuntimeError("unsupported image encoding")

    monkeypatch.setattr(detector, "_load_model", lambda: BrokenModel())
    monkeypatch.setattr(detector, "_selected_class_ids", (0,))
    caplog.set_level("INFO", logger="backend.services.detector")
    with pytest.raises(detector.DetectorError, match="PPE inference failed"):
        detector.run_ppe_inference(tmp_path / "image.jpg", "image")
    assert "stage=before_inference" in caplog.text


def test_upload_frontend_always_clears_progress_after_request():
    source = Path("frontend/app.js").read_text(encoding="utf-8")
    upload_handler = source[source.index("async function uploadTo(endpoint)") : source.index("chooseButton.addEventListener", source.index("async function uploadTo(endpoint)"))]
    assert "timeoutMs: 120000" in upload_handler
    assert "finally {" in upload_handler
    assert "progressWrap.hidden = true" in upload_handler
    assert "progressWrap.classList.remove(\"loading\")" in upload_handler
