# Local live AI inference

The browser's live mode calls the existing FastAPI app at `POST /api/v1/analyses`. The endpoint validates and stores the uploaded image, runs the V2 Health Gate, and only runs the V2.1 condition model when the Health Gate returns `unhealthy`. A configured confidence threshold can produce an abstention; neither threshold was tuned on the fixed test set. Returned confidence is raw, uncalibrated softmax probability and is not diagnostic certainty.

## Existing model artifacts

- Health Gate: `models/vision/v2/health_gate/checkpoints/agriguardian_v2_health_gate_best.pth` (EfficientNet-B0, V2, `Healthy` / `Unhealthy`).
- Condition classifier: `models/vision/v2_1/D/convnext_tiny/best.pth` (ConvNeXt-Tiny, V2.1, the checkpoint's 24-class mapping).
- Preprocessing follows the original V2 Health Gate and V2.1 inference definitions. Model weights are loaded once at API startup. CUDA is selected when available; otherwise both models use CPU.
- Default abstention thresholds are `AGRIGUARDIAN_HEALTH_MIN_CONFIDENCE=0.70` and `AGRIGUARDIAN_CONDITION_MIN_CONFIDENCE=0.70`. Override through the local process environment if needed; do not tune against the frozen test set.
- Local uploads are saved under `uploads/analyses/` and ignored by Git.

## Run locally (PowerShell)

From `C:\Users\Krutharth's PC\AgriGuardian`, in one terminal:

```powershell
.\.venv\Scripts\Activate.ps1
python -m alembic upgrade head
python -m uvicorn backend.app.main:app --reload --host 127.0.0.1 --port 8000
```

In a second terminal:

```powershell
cd "C:\Users\Krutharth's PC\AgriGuardian"
.\.venv\Scripts\Activate.ps1
python -m http.server 4173 --directory frontend
```

Open the app at `http://127.0.0.1:4173/` (the API address comes from `frontend/config.js`). Full setup, configuration and test commands are in `docs/SETUP.md`.

Check OpenAPI and readiness at `http://127.0.0.1:8000/docs` and `http://127.0.0.1:8000/api/v1/health/ready`.

Run the integration checks after both servers and PostgreSQL are running (see `docs/SETUP.md` for the access-token variable that enables the three authenticated cases):

```powershell
python -m pytest tests/test_live_ai_inference.py -v
```

Uploads are rejected when the bytes are not a decodable JPEG/PNG/WEBP (400), larger than 10 MB or 40 megapixels (413), or the notes exceed 5,000 characters (422). The original bytes are stored unchanged under the format detected from the file itself. A job that fails stores no prediction; the analysis record exposes only a generic `failure_reason`, and the exception detail stays in the server log.

The endpoint accepts JPEG, PNG, or WEBP up to 10 MB; optional `field_id`, `crop_cycle_id`, and `notes`; and stores completed or failed model results with the related metadata. `GET /api/v1/health/ready` reports database, both model states, and CUDA state. Existing `POST /api/v1/analysis/disease` and farm/field/crop-cycle routes remain available.

The analysis is an AI observation for agronomic review. It does not recommend pesticide chemicals or treatment actions.
