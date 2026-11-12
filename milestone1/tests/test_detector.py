from __future__ import annotations

import logging
from types import SimpleNamespace

from backend.services import detector


CLASS_NAMES = {
    0: "helmet",
    1: "gloves",
    2: "vest",
    3: "boots",
    4: "goggles",
    5: "none",
    6: "Person",
    7: "no_helmet",
    8: "no_goggle",
    9: "no_gloves",
    10: "no_boots",
}


class Scalar:
    def __init__(self, value):
        self.value = value

    def item(self):
        return self.value


class Box:
    def __init__(self, class_id, confidence):
        self.cls = Scalar(class_id)
        self.conf = Scalar(confidence)
        self.xyxy = [SimpleNamespace(tolist=lambda: [1.0, 2.0, 3.0, 4.0])]


def test_all_checkpoint_classes_are_selected_with_correct_ids(monkeypatch):
    monkeypatch.delenv("PPE_CLASS_NAMES", raising=False)

    mapping = detector._name_mapping(CLASS_NAMES)

    assert mapping == CLASS_NAMES
    assert detector._select_ppe_classes(mapping) == tuple(range(11))


def test_inference_retains_all_classes_and_logs_raw_and_filtered(monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="backend.services.detector")
    boxes = [
        Box(class_id, 0.31 if class_id in {1, 3, 4, 8, 9, 10} else 0.80 + class_id / 100)
        for class_id in CLASS_NAMES
    ]
    result = SimpleNamespace(
        names=CLASS_NAMES,
        boxes=boxes,
        plot=lambda: object(),
    )
    captured = {}

    class FakeModel:
        def predict(self, **kwargs):
            captured.update(kwargs)
            return [result]

    checkpoint = tmp_path / "best.pt"
    monkeypatch.setattr(detector, "_load_model", lambda: FakeModel())
    monkeypatch.setattr(detector, "_selected_class_ids", tuple(range(11)))
    monkeypatch.setattr(detector, "_model_key", (str(checkpoint), 1, ""))
    monkeypatch.setattr(detector, "ANNOTATED_DIR", tmp_path / "annotated")
    monkeypatch.setattr(detector.cv2, "imwrite", lambda *args: True)
    monkeypatch.delenv("DETECTOR_CONF_THRESHOLD", raising=False)

    result_data = detector.run_ppe_inference(tmp_path / "input.jpg", "image")

    assert [detection["class_id"] for detection in result_data["detections"]] == list(range(11))
    assert [detection["class_name"] for detection in result_data["detections"]] == list(CLASS_NAMES.values())
    assert result_data["detections"][1]["confidence"] == 0.31
    assert captured["conf"] == 0.25
    assert captured["classes"] == list(range(11))
    assert captured["stream"] is False
    assert "raw_model_detections=" in caplog.text
    assert "final_filtered_detections=" in caplog.text
    for class_id, class_name in CLASS_NAMES.items():
        assert f"'class_id': {class_id}" in caplog.text
        assert f"'class_name': '{class_name}'" in caplog.text
