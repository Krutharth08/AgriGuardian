# AgriGuardian — Product Requirements Document

Dec 13, 2026 · @Krutharth · Team KSHETRIX · Tech Expo 2027

## Overview

AgriGuardian is a free AI crop doctor for Indian smallholder farmers: a phone photo or short video of a crop gives a plain-language diagnosis, cited treatment options and field-level weather and outbreak warnings, in the farmer's language. It is live as a working prototype at [agriguardian-two.vercel.app](https://agriguardian-two.vercel.app) and is Team KSHETRIX's entry for Tech Expo 2027 (28–29 January 2027).

**Vision:** every small farmer has an honest crop doctor in their pocket that says "not sure" instead of guessing, recommends only cited treatments, and connects them to safe, precise spraying.

| Item | Detail |
| --- | --- |
| Product | AgriGuardian (AI crop health and farm advisory PWA) |
| Team | Team KSHETRIX |
| Track | AgriTech & AI |
| Type | Software, working model |
| Stage | Prototype, live on the web |
| Live site | [agriguardian-two.vercel.app](https://agriguardian-two.vercel.app) |
| Code | GitHub: Krutharth08/AgriGuardian |
| AI model files | [huggingface.co/krutharth/agriguardian-models](https://huggingface.co/krutharth/agriguardian-models) |

## Problem statement

Indian smallholder farmers lose an estimated 10–30% of crop production every year to insect pests, diseases and weeds (Ministry of Agriculture & Farmers Welfare). 86% of India's farm holdings are small or marginal, averaging about 1.08 ha (Agriculture Census 2015-16), and these farmers rarely get timely, trustworthy help.

- **Late diagnosis:** farmers cannot identify the pest or disease themselves, and experts (KVK, agriculture officers) are far away.
- **Untrusted advice:** most advice comes from shops that sell pesticides, so doses are guessed and money is wasted.
- **Weak apps:** existing apps guess even on unclear photos, give treatments without official sources, work mostly in English and never check whether the treatment worked.
- **No field location:** farmers rarely know their field's coordinates, so field-level weather and outbreak warnings, and precise spraying, are not possible.
- **Unsafe spraying:** whole fields are sprayed by hand, often without protective equipment; drone spraying needs exact boundaries, the right product and dose, and safety checks.

## Goals, non-goals and success metrics

**Goals**

1. Detect 34 pest and disease conditions from a photo or short video, and say "not sure, retake the photo" instead of guessing.
2. Show only treatments cited to ICAR, state agricultural universities or DPPQS, with exact label doses, gated by agronomist review.
3. Work in the farmer's language on any smartphone, with read-aloud.
4. Give each field a 7-day weather forecast with alerts, and warn of disease outbreaks nearby.
5. Measure whether treatments worked (7-day follow-up) and learn from real outcomes.
6. Connect verified treatments to licensed shops and drone operators for safe spraying.

**Non-goals (for now)**

- Selling inputs or taking payments in the app.
- Replacing agronomists: every result is an AI observation, not a diagnosis.
- Autonomous drone flights without human approvals.

**Success metrics**

| Metric | Target | Current |
| --- | --- | --- |
| Disease macro-F1 on Indian field photos | ≥ 75% | 70.9% (v4) |
| Health (healthy vs sick) macro-F1 on Indian field photos | ≥ 80% | 77.8% (v4) |
| Diagnosis time on CPU | < 2 s | \~0.5 s |
| Unclear photos answered "not sure" instead of a wrong guess | most | 3 of 36 photos abstained in the batch test |
| Treatments verified by an agronomist | all 77 | 0 |
| Follow-ups recorded within 7 days | ≥ 50% of diagnoses | not yet measured |

## Users and personas

| User | Who they are | What they need from AgriGuardian |
| --- | --- | --- |
| Farmer | Smallholder with 1–2 ha, basic smartphone, local language | Quick answer from a photo, what to do now, weather warnings, a trusted dose, help without English |
| Agronomist | KVK scientist or qualified agronomist | A review queue to verify or retire treatments, with sources and history |
| Shopkeeper | Licensed agro-chemical store | Spray requests for products in stock, stock list, chemical load confirmation |
| Drone operator | Licensed operator with a Remote Pilot Certificate and DGCA-certified drone | Spray jobs nearby, mission planning, pre-flight weather check |
| Admin | AgriGuardian team | Verify shops, operators and drones; manage reviewers; watch model health |
| KVK / extension officer | Government extension staff | Visibility of disease clusters in their area (planned) |

## User journeys

**1. Set up a farm and field**

1. Farmer signs in (Google, email or phone OTP) and picks a language.
2. Creates a farm (name, village, district, state).
3. Adds a field: taps "Use my phone's location", or walks the field and taps "Add this corner" at each corner; the app draws the field and calculates its area in hectares and acres.
4. Adds a crop cycle (crop, season, sowing date).

**2. Check a crop**

1. Farmer taps "Check my crop" and takes a photo or a 2–30 s video.
2. The AI checks health, then the condition (34 classes), in about 0.5 s.
3. The result card shows a traffic light (healthy / problem found / not sure), the disease name in the farmer's language, how sure the AI is, and what to do now.
4. Actions: Listen (read aloud), Call Kisan Call Centre 1800-180-1551, Share on WhatsApp, Treatment options.
5. An unclear photo gets "not sure, retake the photo" instead of a guess.

**3. Treatment and follow-up**

1. Treatment options show only cited products with the exact label dose, per hectare and per acre, and the source.
2. Each product is marked "not yet checked by an agronomist" until a reviewer verifies it.
3. Seven days later the app asks: improved, no change or worse? These outcomes build real efficacy data.

**4. Drone spray order (prototype)**

1. Farmer orders a spray for a verified, drone-approved product.
2. Nearby licensed shops with that product in stock get a spray request; the first to accept wins.
3. A licensed drone operator accepts the job and plans the mission; a pre-flight weather check runs.
4. Three human approvals lock the plan (SHA-256); the shop confirms the chemical load.
5. The drone sprays; the farmer sees each step on the Orders page.

## Functional requirements

Status: **Live** = on the production site; **Prototype** = built and tested but blocked or not field-tested; **Planned** = not built.

| # | Module | Requirement | Status |
| --- | --- | --- | --- |
| F1 | Sign-in | Google, email and phone OTP sign-in (Supabase); roles: farmer, agronomist, store, operator, admin | Live |
| F2 | Farms and fields | Create farms, fields and crop cycles; archive instead of delete | Live |
| F3 | Field location | Use the phone's GPS for a field point; walk the boundary corner by corner with accuracy warnings, map preview and area | Live |
| F4 | Crop photo check | Upload or camera photo, resized on the phone; health + 34 conditions; abstains when unsure | Live |
| F5 | Video check | 2–30 s video up to 4 MB; frames sampled on the server and analysed | Live |
| F6 | Farmer result card | Traffic light, plain-language result, what to do now, Listen, Kisan Call Centre, WhatsApp share, expert details folded away | Live |
| F7 | Languages | Menu in 23 Indian languages; farmer screens drafted in Hindi, Gujarati, Marathi, Telugu, Tamil, Punjabi; 34 disease names in Hindi, Gujarati, Marathi | Live (translations unreviewed) |
| F8 | Treatment options | 77 cited entries for 14 crops (ICAR, TNAU, DPPQS); exact label dose per ha and per acre; per 15-litre tank when the source gives water volume | Live |
| F9 | Treatment review | Agronomist queue to verify or retire entries with credentials, history and audit; auto-retracted if the source entry changes | Live (0 of 77 verified) |
| F10 | Follow-ups | 7-day follow-up: improved / no change / worse; efficacy summary | Live |
| F11 | Outbreak alerts | Alert when 3+ fields within 25 km have the same condition in 14 days; neighbours shown only as count + distance band | Live |
| F12 | Field weather | 7-day forecast per field (Open-Meteo, MET Norway fallback); alerts for heavy rain, heat, cold, wind, thunderstorm on IMD thresholds | Live |
| F13 | Yield and income | Estimate from official statistics and MSP / mandi price | Live |
| F14 | Reports | Download JSON; Print / Save as PDF report of farms, fields and crop checks | Live |
| F15 | Spray orders | Farmer orders a spray for a verified, drone-approved product; nearest shop with stock, then a licensed operator | Prototype (blocked: no verified product) |
| F16 | Shop dashboard | Register with licence; stock list with search; spray requests with countdown; order tabs; load confirmation; live refresh | Built (deploy pending) |
| F17 | Operator dashboard | Register with RPC; drones; spray jobs with countdown; mission planning (QGroundControl / MAVLink); mission-log CSV | Built (deploy pending) |
| F18 | Admin | Verify shops, operators, drones; manage reviewers; model registry with live status and test scores | Live |
| F19 | Learning loop | Farmer feedback reviewed by humans before it can be used for retraining behind release gates | Live |
| F20 | Notifications | In-app bell; optional phone push for weather and order updates | Live |

## AI models

Production runs BioCLIP v4 for health and disease; each model ships only if it beats the previous one on frozen Indian field photos and passes its release bar. "Field test" = frozen ICAR + Digital Green Indian field-photo test set; "external test" = held-out PlantDoc, Mendeley and other public images.

| Model | Status | Method | Field test | External test |
| --- | --- | --- | --- | --- |
| v4 health head | Live | BioCLIP ViT-B/16 fine-tuned, multi-head, 224 px, temperature-calibrated, abstains when unsure | 85.2% acc · 77.8% macro-F1 | 97.7% acc · 96.5% macro-F1 |
| v4 condition head (34 classes) | Live | Same model | 79.3% acc · 70.9% macro-F1 (24 legacy classes) | 96.4% acc |
| v4 crop head (57 crops) | Not released | Same model | 92.0% acc, but macro-F1 61.7% < 75% bar | 92.6% acc · 88.7% macro-F1 |
| V2.1 condition | Fallback | ConvNeXt-Tiny, 24 classes | 70.9% acc · 61.7% macro-F1 | — |
| V2 health gate | Fallback | EfficientNet-B0, healthy vs unhealthy | 84.0% acc · 76.0% macro-F1 | — |
| Crop validator v1 | Not released | 9-class crop checker | 81.5% acc · 70.2% macro-F1 | 88.8% acc · 44.9% macro-F1 |
| Aerial spot detector v1 | Not released | LR-ASPP MobileNetV3 weed segmentation for drone images | patch precision 55% (bar 60%) | — |

- **Training data:** about 22,500 training and 5,000 validation images, from ICAR + Digital Green field photos (weighted 3×), PlantDoc, Mendeley (Ghana crop pest, papaya), iNatAg-mini and Project-AgML sets.
- **Training:** on the team's RTX 5060 laptop GPU. A 15-round rerun (9 Dec 2026) did not beat v4 on field photos, so v4 stays live.
- **Live check:** 36 photos across 12 crops gave 30 correct, 3 wrong, 3 "not sure"; Turcicum Leaf Blight on maize detected at 83.4% in \~0.5 s on CPU.
- **Serving:** checkpoints are stored on Hugging Face and loaded by the Vercel server, each checked against a pinned SHA-256.
- **Weak classes:** Thrips, Mosaic Virus, Papaya Ring Spot, Leaf Miner, Anthracnose need more reviewed field photos.

## Non-functional requirements

| Area | Requirement |
| --- | --- |
| Safety | Every AI result is labelled "AI observation, not a diagnosis"; abstain when unsure; never show a treatment without a source; no product marked verified without a credentialed reviewer; drone approval needs CIB&RC / MoA&FW / DPPQS evidence |
| Honesty | No fake data, demo logins or mocked predictions in production; translations labelled as drafts until reviewed |
| Privacy | Neighbouring farms shown only as a count and a distance band; shops see the farmer's name only after accepting, never the phone; GPS read only on tap, no background tracking; photos in a private bucket |
| Security | Supabase-verified sign-in, role checks on every route, CSP and security headers, SHA-256-pinned model files, secrets only in Vercel environment variables |
| Performance | Diagnosis \~0.5 s on CPU; signed-in API calls 0.3–0.6 s; AI engine loaded only when needed |
| Reliability | Weather falls back from Open-Meteo to MET Norway; model files on Hugging Face after Vercel Blob was suspended; reversible database migrations |
| Accessibility | Works on low-end phones (390 px screens), large touch targets, read-aloud, icons with text |
| Languages | 23 Indian languages in the menu; farmer screens in 7 languages |
| Quality | \~560 automated tests (backend + frontend) run before every deploy |

## Architecture and tech stack

One Python FastAPI server on Vercel serves the phone app, runs the AI on CPU and talks to Supabase, Neon, Hugging Face and the weather services.

_Architecture diagram: see [PRD.pdf](PRD.pdf), page with "Architecture and tech stack"._

Models are trained on the team's laptop and published to Hugging Face only after passing their release gates; the server downloads them on first use and checks each file's SHA-256.

| Layer | Technology |
| --- | --- |
| Frontend | Progressive web app: HTML, CSS, JavaScript; Leaflet maps |
| Backend | Python FastAPI on Vercel (Fluid compute, scheduled jobs) |
| Database | PostgreSQL + PostGIS on Neon (Alembic migrations) |
| Sign-in | Supabase Auth |
| File storage | Supabase Storage (private bucket) |
| AI | PyTorch; BioCLIP ViT-B/16; EfficientNet-B0 and ConvNeXt-Tiny fallbacks |
| Model hosting | Hugging Face model repo |
| Weather | Open-Meteo, MET Norway |
| Drone mission files | QGroundControl / MAVLink plans |

## Competition and differentiation

AgriGuardian's edge is honesty and the full chain: it says "not sure", cites every dose, has no input-sales conflict, checks results after 7 days and leads to safe, licensed spraying.

| Product | What it does | Where AgriGuardian differs |
| --- | --- | --- |
| Plantix | Photo diagnosis (\~800 crop-disease pairs), 20 languages, input marketplace | Abstains when unsure; cited treatments with agronomist gate; no sales conflict; video; follow-up; field weather and outbreak alerts |
| Govt NPSS app | AI pest surveillance for 61 crops | Farmer-first result card in local language; treatment advice and follow-up; spray-order chain |
| DeHaat, AgroStar | Advisory plus input sales | No input-sales conflict; every dose cited; human review before products can be ordered |
| Drone booking (Garuda, IoTechWorld, BhuMeet) | Book a drone spray | Diagnosis first, then a verified product, licensed shop and operator, weather check and 3 approvals |

Competitor details are from public information (December 2026) and are not independently verified.

## Roadmap

The product is live as a crop-check and advice app; the next step is a supervised pilot, and drone spraying stays future scope until certified partners are in place.

_Roadmap diagram: see [PRD.pdf](PRD.pdf), page with "Roadmap"._

| Milestone | Target |
| --- | --- |
| Tech Expo 2027, Phase 1 (PPT) and live demo | 28–29 Jan 2027 |
| First treatments verified by an agronomist | Before any field pilot |
| KVK / FPO pilot with real farmers | 2027 |
| Licensed drone spraying with certified operators | After pilot and regulatory sign-off |

## Risks, open questions and dependencies

| Risk or dependency | Impact | Mitigation / next step |
| --- | --- | --- |
| No treatment verified by an agronomist | Spray orders cannot run; trust in advice | Onboard a KVK agronomist to review at least the most common products |
| Photo storage: Supabase secret key not yet set | Farmer photos kept only on temporary disk | Paste the Supabase secret key in the production deploy |
| Translations are AI drafts | Wrong wording could mislead farmers | Native-speaker review of Hindi and Gujarati first |
| Weak disease classes and small test sets (2–8 images per rare class) | Lower accuracy on some diseases | Collect reviewed field photos; retrain behind release gates |
| Crop head below release bar | App relies on the farmer's saved crop | More photos per crop; retrain |
| No trade names or CIB&RC registration numbers in the knowledge base | Farmers must match products on the label | Copy from real product labels |
| Free-plan limits (Vercel, Supabase, Neon, Hugging Face) | Services can be paused, as Vercel Blob was | Monitor usage; upgrade before a public pilot |
| Drone rules (DGCA type certificate, Remote Pilot Certificate, CIB&RC drone approval) | Spraying cannot go live without them | Partner with certified operators; keep drone spraying as future scope |

**Open questions**

- Which KVK or university partner will verify treatments?
- Will the first pilot be in Gujarat (Anand) or another district?
- Should farmers be able to buy chemicals for pickup without a drone order?
