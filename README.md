# AgriGuardian

**An AI crop doctor that knows when it doesn't know.** A farmer takes a photo or a short video of a sick plant and gets a plain-language result in their own language: healthy, problem found, or "not sure, retake the photo". Each problem comes with treatment options cited to official sources (ICAR, TNAU, DPPQS).

Team **KSHETRIX** · Tech Expo 2027 · Track: AgriTech & AI

- **Live app:** https://agriguardian-two.vercel.app
- **Product requirements (PRD):** [docs/product/PRD.md](docs/product/PRD.md) ([PDF with diagrams](docs/product/PRD.pdf))
- **Model files:** [huggingface.co/krutharth/agriguardian-models](https://huggingface.co/krutharth/agriguardian-models)

> AgriGuardian gives AI observations, not diagnoses. Treatment entries are marked "not yet checked by an agronomist" until a qualified reviewer verifies them. Confirm with your local KVK or agriculture officer before spraying.

## What it does

| Feature | Status |
| --- | --- |
| Crop check from a photo or a 2–30 s video: health plus 34 pest and disease conditions, about 0.5 s on CPU | Live |
| Abstains ("not sure") instead of guessing on unclear photos | Live |
| Treatment options: 77 cited entries for 14 crops, exact label dose per hectare and per acre | Live |
| Agronomist review queue for treatments, with audit trail | Live |
| 7-day follow-up: improved / no change / worse | Live |
| Field weather alerts (Open-Meteo, MET Norway fallback, IMD thresholds) | Live |
| Outbreak alerts: 3+ fields within 25 km with the same problem in 14 days | Live |
| Farms, fields and crop cycles; field boundary from the phone's GPS | Live |
| Yield and income estimate (official statistics, MSP / mandi prices) | Live |
| Menu in 23 Indian languages; farmer screens in 7 | Live (translations not yet reviewed) |
| Printable farm report | Live |
| Shop and drone-operator dashboards with an order inbox | Built |
| Drone spray orders with licensed shops and operators | Prototype; future scope |

## AI models

| Model | Status | Indian field-photo test |
| --- | --- | --- |
| BioCLIP ViT-B/16 v4, health head | Live | 85.2% accuracy · 77.8% macro-F1 |
| BioCLIP ViT-B/16 v4, condition head (34 classes) | Live | 79.3% accuracy · 70.9% macro-F1 |
| ConvNeXt-Tiny V2.1, EfficientNet-B0 V2 | Fallbacks | — |

A model goes live only if it beats the current one on a frozen set of Indian field photos (ICAR + Digital Green) and passes its release bar. The crop-identification head reached 92% accuracy but missed the macro-F1 bar, so it was not released.

## Architecture

```
Phone (PWA: HTML, CSS, JS)
        │
        ▼
Vercel: FastAPI (Python)  ──► Supabase Auth (Google, email, phone OTP)
        │                 ──► Neon PostgreSQL + PostGIS
        │                 ──► Supabase Storage (private photo bucket)
        │                 ──► Open-Meteo / MET Norway (weather)
        ▼
AI engine (PyTorch, CPU) ◄── Hugging Face model repo (SHA-256 pinned)
```

## Repository layout

| Path | Contents |
| --- | --- |
| `backend/` | FastAPI app, services, Alembic migrations |
| `frontend/` | Progressive web app (no build step) |
| `tests/` | Backend (pytest) and frontend (`node --test`) tests |
| `scripts/` | Training, evaluation, Hugging Face upload and deploy scripts |
| `docs/` | Setup, test plan, product requirements, design notes |
| `data/` | Treatment knowledge base and reference data |

## Run locally

See [docs/SETUP.md](docs/SETUP.md) for full steps. In short (Windows, PowerShell):

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env      # then fill in your own values; never commit .env
.\Start_AgriGuardian.bat
```

## Tests

```bash
pytest                              # backend (needs PostgreSQL + PostGIS)
node --test tests/frontend/*.mjs    # frontend
```

## Credits

Data: ICAR + Digital Green field images, PlantDoc (Singh et al., 2020), Mendeley Data, iNatAg, Project AgML. Model base: BioCLIP (Stevens et al., CVPR 2024). Treatment sources: ICAR-IIMR, TNAU Agritech, DPPQS. Weather: Open-Meteo and MET Norway (CC BY 4.0).
