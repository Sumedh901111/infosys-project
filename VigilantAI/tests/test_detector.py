from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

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


def test_person_crop_refinement_keeps_threshold_and_maps_boxes(monkeypatch):
    np = pytest.importorskip("numpy")
    monkeypatch.setenv("VIGILANTAI_PERSON_CONFIDENCE", "0.40")
    names = {**CLASS_NAMES}
    person = {"class_id": 6, "class_name": "Person", "confidence": 0.8, "bbox_xyxy": [10, 5, 90, 95]}
    detections = [person, {"class_id": 0, "class_name": "helmet", "confidence": 0.61, "bbox_xyxy": [35, 6, 55, 24]}]
    raw = []
    calls = []

    class CropBox:
        cls = Scalar(0)
        conf = Scalar(0.82)
        xyxy = [SimpleNamespace(tolist=lambda: [32.0, 4.0, 52.0, 22.0])]

    class FakeModel:
        def predict(self, **kwargs):
            calls.append(kwargs)
            crop_result = SimpleNamespace(names=names, boxes=[CropBox()])
            return [crop_result]

    result = SimpleNamespace(names=names, orig_img=np.zeros((100, 100, 3), dtype=np.uint8))
    added = detector._refine_image_detections_with_person_crops(
        FakeModel(), result, detections, raw, tuple(range(11)), 0.25, 416,
    )

    assert added == 1
    assert len(calls) == 3
    assert all(call["conf"] == 0.25 for call in calls)
    assert all(call["imgsz"] == 416 and call["device"] == "cpu" for call in calls)
    helmet = next(entry for entry in detections if entry["class_name"] == "helmet")
    assert helmet["confidence"] == 0.82
    assert helmet["detection_source"] == "person_crop:head"
    assert helmet["bbox_xyxy"] == [35.0, 6.0, 55.0, 24.0]
    assert raw[0]["inference_source"] == "person_crop:head"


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
    assert captured["imgsz"] == 416
    assert captured["device"] == "cpu"
    assert "raw_model_detections=" in caplog.text
    assert "final_filtered_detections=" in caplog.text
    for class_id, class_name in CLASS_NAMES.items():
        assert f"'class_id': {class_id}" in caplog.text
        assert f"'class_name': '{class_name}'" in caplog.text


def test_video_annotation_records_one_frame_per_sample_and_preserves_duration(monkeypatch, tmp_path):
    plot_calls = []
    class FakeFrame:
        shape = (32, 32, 3)

    results = []
    for _ in range(3):
        results.append(SimpleNamespace(
            names=CLASS_NAMES,
            boxes=[Box(0, 0.91), Box(6, 0.95)],
            plot=lambda: plot_calls.append(True) or FakeFrame(),
        ))

    class FakeModel:
        def predict(self, **kwargs):
            assert kwargs["vid_stride"] == 2
            return iter(results)

    class FakeCapture:
        def __init__(self, _path):
            pass

        def isOpened(self):
            return True

        def get(self, prop):
            if prop == detector.cv2.CAP_PROP_FRAME_COUNT:
                return 6
            return 30.0

        def release(self):
            pass

    writer_calls = {}

    class FakeWriter:
        def __init__(self, path, _fourcc, fps, _size):
            writer_calls.update(path=path, fps=fps, frames=[])

        def isOpened(self):
            return True

        def write(self, frame):
            writer_calls["frames"].append(frame)

        def release(self):
            from pathlib import Path
            Path(writer_calls["path"]).write_bytes(b"test-video")

    monkeypatch.setattr(detector, "_load_model", lambda: FakeModel())
    monkeypatch.setattr(detector, "_selected_class_ids", tuple(range(11)))
    monkeypatch.setattr(detector, "_model_key", (str(tmp_path / "best.pt"), 1, ""))
    monkeypatch.setattr(detector, "ANNOTATED_DIR", tmp_path / "annotated")
    monkeypatch.setattr(detector.cv2, "VideoCapture", FakeCapture)
    monkeypatch.setattr(detector.cv2, "VideoWriter", FakeWriter)
    monkeypatch.setattr(detector.cv2, "VideoWriter_fourcc", lambda *args: args)
    monkeypatch.setenv("VIDEO_FRAME_INTERVAL", "2")

    output = detector.run_ppe_inference(tmp_path / "input.mp4", "video")

    assert len(plot_calls) == 3
    assert len(writer_calls["frames"]) == 3
    assert writer_calls["fps"] == 15.0
    assert output["video_summary"]["total_frames"] == 6
    assert output["video_summary"]["frames_processed"] == 3
    assert output["video_summary"]["person_detections"] == 3
    assert output["video_summary"]["unique_worker_count"] is None
    assert [item["frame_index"] for item in output["detections"] if item["class_name"] == "Person"] == [0, 2, 4]


def test_inference_slot_rejects_concurrent_memory_intensive_request(monkeypatch, tmp_path):
    entered = threading.Event()
    release = threading.Event()

    def blocked(_path, _media_type):
        entered.set()
        assert release.wait(timeout=5)
        return {"detections": [], "annotated_filename": None, "video_summary": None}

    monkeypatch.setattr(detector, "_run_ppe_inference_locked", blocked)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(detector.run_ppe_inference, tmp_path / "one.jpg", "image")
        assert entered.wait(timeout=5)
        try:
            with pytest.raises(detector.DetectorBusyError, match="retry this upload"):
                detector.run_ppe_inference(tmp_path / "two.jpg", "image")
        finally:
            release.set()
        assert first.result(timeout=5)["detections"] == []
