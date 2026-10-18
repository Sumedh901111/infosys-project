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

No safety-rule evaluation or violation labels are currently configured. The detector does not set `violation`; do not interpret missing PPE or compliance from raw detections until project-specific safety rules are defined and tested. Annotated output generation is also not implemented.
