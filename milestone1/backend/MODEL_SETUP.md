# Local PPE model setup

VigilantAI does not download model files. This project defaults to its verified local checkpoint at `runs/detect/runs/ppe/vigilantai_ppe/weights/best.pt`. You can override it with `PPE_MODEL_PATH`.

```bash
cd "/Users/sumedhpravinbodke/Desktop/infosys project/milestone1"
source .venv/bin/activate
export PPE_MODEL_PATH="$PWD/runs/detect/runs/ppe/vigilantai_ppe/weights/best.pt"
python -c 'import os; from pathlib import Path; p=Path(os.environ["PPE_MODEL_PATH"]); print(p.resolve(), p.is_file(), os.access(p, os.R_OK))'
python -m uvicorn backend.main:app --reload
```

The export and Uvicorn command must run in the same terminal so the server process inherits `PPE_MODEL_PATH`; exporting it in another terminal does not change an already-running server. Relative overrides resolve from the project root, and absolute overrides are also supported. The backend checks file existence, readability, and the `.pt` extension, then loads and caches the model on the first status or analysis request. A `.pt` file may use Python/PyTorch serialization; only load checkpoint files from a source you trust. Load and inference errors are recorded as failed analyses and do not affect the validation-only upload endpoint.

## Class labels

The checkpoint must be an Ultralytics-compatible object detector whose `names` mapping identifies PPE categories. This checkpoint reports `helmet`, `gloves`, `vest`, `boots`, `goggles`, `none`, `Person`, `no_helmet`, `no_goggle`, `no_gloves`, and `no_boots`. By default, the detector selects the PPE labels plus the auxiliary `none` and `Person` labels. A general-purpose model whose classes only cover everyday objects is rejected.

Set `PPE_CLASS_NAMES` to exact comma-separated PPE labels from that checkpoint before starting the server when you need to select a subset:

```bash
export PPE_CLASS_NAMES="<exact PPE label>,<another exact PPE label>"
```

At least one selected label must contain a recognized PPE term; selecting only a general class such as `person` is rejected. Checkpoint labels are case-insensitive for matching, but spelling and punctuation otherwise need to correspond to the model's names. Opaque labels such as `class0` are not accepted automatically because the backend cannot verify that they represent PPE; use meaningful class names or review and add an explicit mapping before enabling those labels.

Each returned detection contains `class_id`, `class_name`, `confidence` (0 to 1), and pixel-space `bbox_xyxy` coordinates. Video inference streams decoded model results rather than retaining all frames. Successful image inference also saves a generated annotated JPEG, which is shown in Results. Successful inference may legitimately return zero detections. Analysis is marked completed only after model loading, class validation, and inference all succeed.

## Person-level PPE scoring

The current rule defaults are assumptions for a generic site, not a substitute for the employer's written PPE policy:

- Required items: `helmet,vest,gloves,goggles,boots` (`VIGILANTAI_REQUIRED_PPE`)
- Minimum PPE evidence confidence: `0.70` (`VIGILANTAI_PPE_CONFIDENCE`)
- Minimum person-box confidence: `0.40` (`VIGILANTAI_PERSON_CONFIDENCE`)
- Inference image size: `416` pixels (`VIGILANTAI_INFERENCE_IMGSZ`, bounded to 320–640; default 416)
- Default item weights: equal weights; override with a JSON object in `VIGILANTAI_PPE_WEIGHTS`, for example `{"helmet": 2, "vest": 1}`

For each image, a PPE item's box center must fall inside exactly one qualifying `Person` box. If it falls inside zero or multiple person boxes, it is left unassigned. The system scores only configured items with unambiguous, above-threshold evidence: a positive PPE class means present, and an explicit matching class such as `no_helmet` means missing. Both signals together are conflicting evidence. An absent detection, a low-confidence detection, and the general `none` class do not prove a violation.

The score is `100 * sum(weights for present required items) / sum(weights for all required items)`. A score is withheld unless every configured item has either positive or explicit negative evidence. Risk bands are `low` (90-100), `moderate` (70-89.9), and `high` (0-69.9); these are triage labels for this formula, not a legal compliance certification. Explicit missing-item flags are model-indicated rule results, not independent human confirmation. No worker identity or tracking is performed. Person-level scoring is therefore unavailable for videos; their model detections remain available without person scores.

Set configuration in the same terminal before starting FastAPI:

```bash
export VIGILANTAI_REQUIRED_PPE="helmet,vest,gloves,goggles,boots"
export VIGILANTAI_PPE_CONFIDENCE="0.70"
export VIGILANTAI_PERSON_CONFIDENCE="0.40"
export VIGILANTAI_PPE_WEIGHTS='{"helmet": 1, "vest": 1, "gloves": 1, "goggles": 1, "boots": 1}'
```

The Render Free configuration forces CPU inference and uses an inference image size of 416 to reduce activation memory relative to 640. This keeps the same trained checkpoint and classes, but lower resolution can change detections and may reduce recall for small or distant PPE. It is a resource tradeoff, not an accuracy-equivalent setting; validate against the deployment image set before relying on its results. Video analysis samples every fifth frame by default, accepts videos up to 60 seconds, and stops at 180 sampled frames (about 30 seconds at 30 fps with the default sampling interval). Media uploads are limited to 25 MiB, image/video sides to 8192 pixels, and image/frame area to 20 megapixels.

The assessment is stored once on the analysis record. Existing records are migrated with a nullable assessment field and are not retroactively scored. Analytics counts only saved assessments and exposes score samples, trends, risk bands, and explicit negative-class evidence separately from raw detections.
