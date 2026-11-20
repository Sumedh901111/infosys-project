import importlib.util
import logging
import os
import re
import resource
import sys
import threading
import time
from pathlib import Path
from uuid import uuid4

from backend.config import ANNOTATED_DIR, PROJECT_DIR

BASE_DIR = PROJECT_DIR
DEFAULT_MODEL_PATH = (
    BASE_DIR / "runs" / "detect" / "runs" / "ppe" / "vigilantai_ppe" / "weights" / "best.pt"
)
PPE_NAME_MARKERS = {
    "boot",
    "boots",
    "earplug",
    "earplugs",
    "glove",
    "gloves",
    "goggle",
    "goggles",
    "hardhat",
    "helmet",
    "harness",
    "mask",
    "ppe",
    "respirator",
    "vest",
    "visor",
}
AUXILIARY_CLASS_MARKERS = {"none", "person"}

logger = logging.getLogger(__name__)


class _LazyOpenCV:
    """Preserve the detector's cv2 module interface without importing it at startup."""
    def __getattr__(self, name):
        import cv2

        return getattr(cv2, name)


cv2 = _LazyOpenCV()
_model = None
_model_key = None
_model_classes = ()
_selected_class_ids = ()
_last_load_error = None
_model_loading = False
_load_lock = threading.Lock()
_inference_lock = threading.RLock()
MAX_VIDEO_SAMPLES = max(1, int(os.getenv("VIGILANTAI_MAX_VIDEO_SAMPLES", "180")))


class DetectorError(Exception):
    """A user-safe model loading or inference error."""


class DetectorBusyError(DetectorError):
    """An inference is already using the single memory-limited model slot."""


def _normalize_name(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()


def _configured_path() -> Path:
    configured_path = os.environ.get("PPE_MODEL_PATH")
    if configured_path and configured_path.strip():
        model_path = Path(configured_path.strip()).expanduser()
        if not model_path.is_absolute():
            model_path = BASE_DIR / model_path
    else:
        model_path = DEFAULT_MODEL_PATH

    if model_path.suffix.casefold() != ".pt":
        raise DetectorError("PPE_MODEL_PATH must point to a local .pt checkpoint.")

    try:
        resolved_path = model_path.resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise DetectorError(
            "The configured PPE checkpoint is missing. Check that PPE_MODEL_PATH points "
            "to the deployed local .pt checkpoint."
        ) from error

    if not resolved_path.is_file() or not os.access(resolved_path, os.R_OK):
        raise DetectorError(
            "The configured PPE checkpoint is not a readable regular file."
        )
    return resolved_path


def _process_memory_mb() -> tuple[str, float | None]:
    """Return current RSS where available, otherwise the process peak RSS."""
    try:
        with open("/proc/self/status", encoding="ascii") as status_file:
            for line in status_file:
                if line.startswith("VmRSS:"):
                    return "rss", int(line.split()[1]) / 1024
    except (OSError, ValueError, IndexError):
        pass

    try:
        peak_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        # macOS reports bytes; Linux and other Unix platforms report KiB.
        return "peak_rss", peak_rss / (1024 * 1024) if sys.platform == "darwin" else peak_rss / 1024
    except (AttributeError, OSError, ValueError):
        return "unavailable", None


def _log_process_memory(stage: str) -> None:
    metric, value = _process_memory_mb()
    if value is None:
        logger.info("PPE process memory stage=%s metric=unavailable", stage)
    else:
        logger.info("PPE process memory stage=%s metric=%s_mb value=%.1f", stage, metric, value)


def _release_predictor_request_state(model) -> None:
    """Drop Ultralytics' references to the last request without touching weights."""
    predictor = getattr(model, "predictor", None)
    if predictor is None:
        return
    for attribute, empty_value in (("results", []), ("batch", None), ("dataset", None), ("_sources", {})):
        if hasattr(predictor, attribute):
            setattr(predictor, attribute, empty_value)


def _path_key(path: Path) -> tuple[str, int, str]:
    try:
        modified_at = path.stat().st_mtime_ns
    except OSError as error:
        raise DetectorError(
            "The configured local PPE checkpoint is no longer accessible."
        ) from error
    return str(path), modified_at, os.environ.get("PPE_CLASS_NAMES", "")


def _name_mapping(names) -> dict[int, str]:
    if isinstance(names, dict):
        return {int(class_id): str(name) for class_id, name in names.items()}
    if isinstance(names, (list, tuple)):
        return {class_id: str(name) for class_id, name in enumerate(names)}
    raise DetectorError("The checkpoint does not expose a YOLO class-name mapping.")


def _select_ppe_classes(names: dict[int, str]) -> tuple[int, ...]:
    configured_names = os.environ.get("PPE_CLASS_NAMES", "")
    if configured_names.strip():
        requested = {_normalize_name(name) for name in configured_names.split(",") if name.strip()}
        mapping = {_normalize_name(name): class_id for class_id, name in names.items()}
        missing = requested - mapping.keys()
        if missing:
            raise DetectorError(
                "PPE_CLASS_NAMES contains labels that are not present in the model. "
                "Use the exact class labels reported by the checkpoint."
            )
        selected = tuple(
            class_id for class_id, name in names.items()
            if _normalize_name(name) in requested
        )
    else:
        selected = tuple(
            class_id for class_id, name in names.items()
            if (
                PPE_NAME_MARKERS | AUXILIARY_CLASS_MARKERS
            ).intersection(_normalize_name(name).split())
        )

    selected_names = [names[class_id] for class_id in selected]
    selected_is_ppe = any(
        PPE_NAME_MARKERS.intersection(_normalize_name(name).split())
        for name in selected_names
    )
    if not selected or not selected_is_ppe:
        raise DetectorError(
            "The selected checkpoint labels do not identify PPE categories. Configure "
            "PPE_CLASS_NAMES with exact helmet, vest, glove, eye-protection, or other "
            "PPE labels from a PPE-trained model."
        )
    return selected


def _load_model():
    global _model, _model_key, _model_classes, _selected_class_ids, _last_load_error, _model_loading

    path = _configured_path()
    key = _path_key(path)
    if importlib.util.find_spec("ultralytics") is None:
        raise DetectorError(
            "PPE detection is unavailable: Ultralytics is not installed in this Python environment."
        )

    if _model is not None:
        if _model_key == key:
            return _model
        raise DetectorError(
            "The PPE model configuration changed after initialization. Restart the service "
            "to load the new checkpoint without creating multiple model copies."
        )

    if _last_load_error and _last_load_error[0] == key:
        raise DetectorError(_last_load_error[1])

    with _load_lock:
        if _model is not None:
            if _model_key == key:
                return _model
            raise DetectorError(
                "The PPE model configuration changed after initialization. Restart the service "
                "to load the new checkpoint without creating multiple model copies."
            )
        if _last_load_error and _last_load_error[0] == key:
            raise DetectorError(_last_load_error[1])
        _model_loading = True
        _log_process_memory("before_model_initialization")
        try:
            from ultralytics import YOLO

            import torch
            import ultralytics

            logger.info(
                "PPE runtime versions torch=%s ultralytics=%s checkpoint_size_mb=%.2f",
                torch.__version__, ultralytics.__version__, path.stat().st_size / (1024 * 1024),
            )
            logger.warning(
                "Loading a local YOLO checkpoint. Only load .pt files from sources you trust."
            )
            model = YOLO(str(path))
            names = _name_mapping(model.names)
            selected_class_ids = _select_ppe_classes(names)
        except DetectorError as error:
            _last_load_error = (key, str(error))
            _model_loading = False
            _log_process_memory("model_initialization_failed")
            raise
        except Exception as error:
            logger.exception("Failed to load the configured local PPE checkpoint")
            safe_error = DetectorError(
                "The configured PPE checkpoint could not be loaded. Check that it is "
                "a trusted, compatible Ultralytics .pt model and that its class labels are correct."
            )
            _last_load_error = (key, str(safe_error))
            _model_loading = False
            _log_process_memory("model_initialization_failed")
            raise safe_error from error

        _model = model
        _model_key = key
        _model_classes = tuple(names[class_id] for class_id in selected_class_ids)
        _selected_class_ids = selected_class_ids
        _last_load_error = None
        _model_loading = False
        _log_process_memory("after_model_initialization")
        return _model


MODEL_PPE_CATEGORIES = {
    "positive_ppe": {
        0: "helmet",
        1: "gloves",
        2: "vest",
        3: "boots",
        4: "goggles",
    },
    "explicit_missing_ppe": {
        7: "no_helmet",
        8: "no_goggle",
        9: "no_gloves",
        10: "no_boots",
    },
    "subject": {
        6: "Person",
    },
    "auxiliary": {
        5: "none",
    },
}

UNSUPPORTED_PPE_CATEGORIES = {
    "hearing_protection": "Hearing protection (earplugs / earmuffs) is not a trained class in the current YOLO model.",
    "respirator_mask": "Respirators and dust masks are not trained classes in the current YOLO model.",
    "face_shield": "Face shields and visors are not trained classes in the current YOLO model.",
    "safety_harness": "Fall-protection harnesses are not trained classes in the current YOLO model.",
    "no_vest": "Explicit 'no_vest' is not a trained class in the current YOLO model (only positive 'vest' is trained).",
}

RETRAINING_REQUIREMENTS = {
    "dataset": "To support missing PPE categories (hearing protection, masks, face shields, safety harnesses, and explicit no_vest), the training dataset must be augmented with annotated bounding boxes for these classes.",
    "model_retraining": "A new YOLO checkpoint must be trained with the updated classes in data.yaml and loaded via PPE_MODEL_PATH.",
}


def detector_status() -> dict:
    """Report detector state without triggering a heavyweight model load."""
    try:
        path = _configured_path()
        key = _path_key(path)
    except DetectorError as error:
        return {
            "available": False,
            "configured": False,
            "state": "unavailable",
            "message": str(error),
        }

    if _model is not None and _model_key == key:
        return {
            "available": True,
            "configured": True,
            "state": "ready",
            "classes": list(_model_classes),
            "class_categories": MODEL_PPE_CATEGORIES,
            "unsupported_classes": UNSUPPORTED_PPE_CATEGORIES,
            "retraining_requirements": RETRAINING_REQUIREMENTS,
            "message": "A local PPE model is loaded and ready for inference.",
        }
    if _model_loading:
        return {"available": False, "configured": True, "state": "loading", "message": "The PPE model is initializing."}
    if _last_load_error and _last_load_error[0] == key:
        return {"available": False, "configured": True, "state": "error", "message": _last_load_error[1]}
    if _model is not None and _model_key != key:
        return {
            "available": False,
            "configured": True,
            "state": "error",
            "message": "The PPE model configuration changed. Restart the service to load the configured checkpoint.",
        }
    return {
        "available": False,
        "configured": True,
        "state": "unavailable",
        "message": "The PPE checkpoint is configured but has not been initialized. It will load when an analysis starts.",
    }


def get_detection_capabilities() -> dict:
    status = detector_status()
    # Only describe classes as supported after reading them from the loaded checkpoint.
    # A configured-but-unavailable checkpoint does not prove model capability.
    supported_classes = list(_model_classes) if status.get("available") else []
    return {
        "status": status,
        "supported_classes": supported_classes,
        "supported_ppe_categories": supported_classes,
        "supported_classes_verified": bool(status.get("available")),
        "class_categories": MODEL_PPE_CATEGORIES,
        "unsupported_classes": UNSUPPORTED_PPE_CATEGORIES,
        "unsupported_ppe_categories": UNSUPPORTED_PPE_CATEGORIES,
        "retraining_requirements": RETRAINING_REQUIREMENTS,
    }


def run_ppe_inference(media_path: Path, media_type: str) -> dict:
    started = time.perf_counter()
    if not _inference_lock.acquire(blocking=False):
        logger.info(
            "PPE request rejected media_type=%s duration_seconds=%.3f reason=busy",
            media_type, time.perf_counter() - started,
        )
        raise DetectorBusyError("PPE analysis is busy. Please retry this upload shortly.")
    try:
        return _run_ppe_inference_locked(media_path, media_type)
    finally:
        logger.info(
            "PPE request complete media_type=%s duration_seconds=%.3f",
            media_type, time.perf_counter() - started,
        )
        _inference_lock.release()


def _run_ppe_inference_locked(media_path: Path, media_type: str) -> dict:
    if media_type not in {"image", "video"}:
        raise DetectorError("Unsupported media type for PPE inference.")

    dimensions = None
    if media_type == "image":
        try:
            from PIL import Image

            with Image.open(media_path) as image:
                dimensions = image.size
        except Exception:
            dimensions = None
    logger.info(
        "PPE request started media_type=%s dimensions=%s",
        media_type, dimensions or "unknown",
    )
    model = _load_model()

    # OpenCV is only needed once an upload is actually being analyzed. Keeping it
    # out of API startup avoids paying its native-library RSS for health checks.
    try:
        with _inference_lock:
            _log_process_memory("before_inference")
            conf_threshold = float(os.getenv("DETECTOR_CONF_THRESHOLD", "0.25"))
            frame_interval = max(1, int(os.getenv("VIDEO_FRAME_INTERVAL", "5")))
            total_frames = 0
            if media_type == "video":
                capture = cv2.VideoCapture(str(media_path))
                try:
                    if capture.isOpened():
                        total_frames = max(0, int(capture.get(cv2.CAP_PROP_FRAME_COUNT)))
                        dimensions = (
                            int(capture.get(cv2.CAP_PROP_FRAME_WIDTH)),
                            int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT)),
                        )
                finally:
                    capture.release()
                logger.info("PPE video dimensions=%s frame_interval=%d", dimensions or "unknown", frame_interval)
            imgsz = max(320, min(640, int(os.getenv("VIGILANTAI_INFERENCE_IMGSZ", "416"))))
            predict_options = {
                "source": str(media_path),
                "conf": conf_threshold,
                "classes": list(_selected_class_ids),
                "stream": media_type == "video",
                "verbose": False,
                "imgsz": imgsz,
                "device": "cpu",
            }
            if media_type == "video":
                # Pass the stride into the decoder so skipped frames avoid model
                # inference as well as annotation work.
                predict_options["vid_stride"] = frame_interval
            results = model.predict(**predict_options)
            _log_process_memory("after_preprocess_inference_nms")
            detections = []
            raw_model_detections = []
            annotation_result = None
            frames_processed = 0
            video_writer = None
            video_output_path = None
            annotated_filename = None
            for sample_index, result in enumerate(results):
                if media_type == "video" and sample_index >= MAX_VIDEO_SAMPLES:
                    raise DetectorError(
                        f"Video exceeds the {MAX_VIDEO_SAMPLES}-sample analysis limit. "
                        "Use a shorter clip or increase VIDEO_FRAME_INTERVAL."
                    )
                frame_index = sample_index
                if media_type == "video":
                    frame_index = sample_index * frame_interval
                    if total_frames <= 0:
                        total_frames = frame_index + 1
                    frames_processed += 1
                if media_type == "image":
                    annotation_result = result
                names = _name_mapping(result.names)
                boxes = result.boxes
                for box in boxes if boxes is not None else []:
                    class_id = int(box.cls.item())
                    class_name = names.get(class_id)
                    confidence = round(float(box.conf.item()), 6)
                    raw_detection = {
                        "class_id": class_id,
                        "class_name": class_name or "unknown",
                        "confidence": confidence,
                    }
                    if media_type == "video":
                        raw_detection["frame_index"] = frame_index
                    raw_model_detections.append(raw_detection)
                    if class_name is None or class_id not in _selected_class_ids:
                        continue
                    coordinates = [round(float(value), 2) for value in box.xyxy[0].tolist()]
                    detection = {
                        "class_id": class_id,
                        "class_name": class_name,
                        "confidence": confidence,
                        "bbox_xyxy": coordinates,
                    }
                    if media_type == "video":
                        detection["frame_index"] = frame_index
                    detections.append(detection)
                if media_type == "video":
                    # Render and persist one sampled frame at a time. Retaining a
                    # whole video's plotted frames can consume hundreds of MB.
                    frame_img = result.plot()
                    if video_writer is None:
                        ANNOTATED_DIR.mkdir(parents=True, exist_ok=True)
                        cap = cv2.VideoCapture(str(media_path))
                        fps = cap.get(cv2.CAP_PROP_FPS)
                        cap.release()
                        if not fps or fps != fps or fps <= 0:
                            fps = 20.0
                        video_output_fps = max(1.0, fps / frame_interval)
                        height, width = frame_img.shape[:2]
                        for codec, suffix in (("avc1", ".mp4"), ("mp4v", ".mp4"), ("XVID", ".avi")):
                            candidate_name = f"{uuid4().hex}{suffix}"
                            candidate_path = ANNOTATED_DIR / candidate_name
                            writer = cv2.VideoWriter(
                                str(candidate_path), cv2.VideoWriter_fourcc(*codec),
                                video_output_fps, (width, height),
                            )
                            if writer.isOpened():
                                video_writer = writer
                                video_output_path = candidate_path
                                annotated_filename = candidate_name
                                break
                            writer.release()
                            candidate_path.unlink(missing_ok=True)
                    if video_writer is not None:
                        video_writer.write(frame_img)
                    del frame_img
            _log_process_memory("after_detection_parsing")
    except Exception as error:
        if "video_writer" in locals() and video_writer is not None:
            video_writer.release()
        if "video_output_path" in locals() and video_output_path is not None:
            video_output_path.unlink(missing_ok=True)
        _release_predictor_request_state(model)
        import gc
        gc.collect()
        logger.exception("PPE inference failed for a validated upload")
        _log_process_memory("inference_failed")
        raise DetectorError(
            "PPE inference failed for this file. Verify that its media format and the "
            "configured model are compatible."
        ) from error

    _log_process_memory("after_inference")

    final_detection_summary = [
        {
            "class_id": detection["class_id"],
            "class_name": detection["class_name"],
            "confidence": detection["confidence"],
            **({"frame_index": detection["frame_index"]} if "frame_index" in detection else {}),
        }
        for detection in detections
    ]
    logger.info(
        "PPE inference diagnostics media_type=%s checkpoint=%s conf_threshold=%.3f selected_class_ids=%s "
        "raw_count=%d raw_model_detections=%s raw_omitted=%d "
        "final_count=%d final_filtered_detections=%s final_omitted=%d",
        media_type,
        Path(_model_key[0]).name if _model_key else "unknown",
        conf_threshold,
        list(_selected_class_ids),
        len(raw_model_detections),
        raw_model_detections[:200],
        max(0, len(raw_model_detections) - 200),
        len(final_detection_summary),
        final_detection_summary[:200],
        max(0, len(final_detection_summary) - 200),
    )

    try:
        _log_process_memory("before_annotation")
        ANNOTATED_DIR.mkdir(parents=True, exist_ok=True)
        if media_type == "image" and annotation_result is not None:
            # Single annotated JPEG for image
            annotated_filename = f"{uuid4().hex}.jpg"
            annotated_path = ANNOTATED_DIR / annotated_filename
            if not cv2.imwrite(str(annotated_path), annotation_result.plot()):
                annotated_path.unlink(missing_ok=True)
                annotated_filename = None
        elif media_type == "video" and video_output_path is not None:
            if video_writer is not None:
                video_writer.release()
                video_writer = None
            if not video_output_path.is_file():
                logger.warning("Annotated video file was not created.")
                annotated_filename = None
        # If no annotated output could be created, keep filename as None
        _log_process_memory("after_annotation")
    except Exception:
        if "video_writer" in locals() and video_writer is not None:
            video_writer.release()
        logger.exception("Could not generate annotated output")
        if annotated_filename:
            (ANNOTATED_DIR / annotated_filename).unlink(missing_ok=True)
            annotated_filename = None

    # Ultralytics results retain CPU tensors and plotted frames. Drop those
    # request-local references once the durable detection summary is built.
    _release_predictor_request_state(model)
    del results, annotation_result
    try:
        del result, boxes, box, frame_img
    except UnboundLocalError:
        pass
    import gc
    gc.collect()
    _log_process_memory("after_inference_cleanup")

    video_summary = None
    if media_type == "video":
        person_detections = sum(1 for item in detections if _normalize_name(item.get("class_name", "")) == "person")
        explicit_missing = sum(1 for item in detections if _normalize_name(item.get("class_name", "")).startswith("no "))
        video_summary = {
            "total_frames": total_frames,
            "frames_processed": frames_processed,
            "frame_sampling_interval": max(1, frame_interval),
            "total_object_detections": len(detections),
            "person_detections": person_detections,
            "ppe_detections": sum(1 for item in detections if _normalize_name(item.get("class_name", "")) not in {"person", "none"}),
            "explicit_missing_ppe_detections": explicit_missing,
            "unique_worker_count": None,
            "unique_worker_count_status": "unavailable; no cross-frame tracking is configured",
        }
    return {
        "detections": detections,
        "annotated_filename": annotated_filename,
        "video_summary": video_summary,
    }
