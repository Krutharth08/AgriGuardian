"""Adds ICAR / TNAU-sourced treatment entries (2026-12-08) to data/treatments/*.json.

Every dose below is copied as the source states it (unit included, no conversion). Every entry is
review.status = "pending_review": the app shows it with a "not yet checked by an agronomist" warning,
and it can never be ordered for drone spraying until a qualified reviewer marks it "verified".
Existing entries are never changed; an id that already exists is skipped. Run from the repository root.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KB = ROOT / "data" / "treatments"
ACCESSED = "2026-12-08"

S = {
    "tnau_8": ("Tamil Nadu Agricultural University, Dept. of Plant Pathology", "SAU",
               "Management of diseases of important Agriculture Crops of Tamil Nadu", "https://agritech.tnau.ac.in/pdf/8.pdf"),
    "iimr_tn": ("ICAR-Indian Institute of Maize Research", "ICAR", "State recommendation for pest and disease management (Tamil Nadu)",
                "https://iimr.icar.gov.in/?p=1212"),
    "iimr_ka": ("ICAR-Indian Institute of Maize Research (AICRP Maize)", "ICAR",
                "Disease management: State wise predominant diseases and their control measures (Karnataka)", "https://aicrpmaize.icar.gov.in/?p=1172"),
    "cpps_2023_08": ("TNAU Centre for Plant Protection Studies", "SAU", "Pest forecast for the month of August 2023",
                     "https://agritech.tnau.ac.in/crop_protection/pdf/2023/CPPS-PSR-August%202023.pdf"),
    "cpps_2023_10": ("TNAU Centre for Plant Protection Studies", "SAU", "Pest forecast for the month of October 2023",
                     "https://agritech.tnau.ac.in/crop_protection/pdf/2023/CPPS-Oct.%202023%20PSR.pdf"),
    "cpps_2023_12": ("TNAU Centre for Plant Protection Studies", "SAU", "Pest forecast for the month of December 2023",
                     "https://agritech.tnau.ac.in/crop_protection/pdf/2023/CPPS-Pest%20Forecast-December%202023.pdf"),
    "cpps_2024_02": ("TNAU Centre for Plant Protection Studies", "SAU", "Pest forecast for the month of February 2024",
                     "https://agritech.tnau.ac.in/crop_protection/pdf/2024/CPPS%20-%20Pest%20Forecast%20Report%20-%20Feb.2024.pdf"),
    "cpps_2024_03": ("TNAU Centre for Plant Protection Studies", "SAU", "Pest forecast for the month of March 2024",
                     "https://agritech.tnau.ac.in/crop_protection/pdf/2024/05.%20CPPS-PSR%20Report-March%202024.pdf"),
    "cpps_2024_12": ("TNAU Centre for Plant Protection Studies", "SAU", "Pest forecast for the month of December 2024",
                     "https://agritech.tnau.ac.in/crop_protection/pdf/2024/05.%20Pest%20Forecast%20Report%20December%202024.pdf"),
    "cpps_2025_06": ("TNAU Centre for Plant Protection Studies", "SAU", "Pest forecast for the month of June 2025",
                     "https://agritech.tnau.ac.in/crop_protection/pdf/2025/05.%20Pest%20Forecast%20report-%20June%202025.pdf"),
    "cpps_2025_07": ("TNAU Centre for Plant Protection Studies", "SAU", "Pest forecast for the month of July 2025",
                     "https://agritech.tnau.ac.in/crop_protection/pdf/2025/05.%20Pest%20forecast%20Report%20-%20July%202025.pdf"),
    "tnau_tomato_eb": ("TNAU Agritech Portal (Dept. of Plant Pathology)", "SAU", "Tomato - Early blight (Alternaria solani)",
                       "https://agritech.tnau.ac.in/crop_protection/tomato_diseases_2.html"),
    "tnau_tomato_lb": ("TNAU Agritech Portal (Dept. of Plant Pathology)", "SAU", "Tomato - Late blight (Phytophthora infestans)",
                       "https://agritech.tnau.ac.in/crop_protection/tomato_diseases_8.html"),
    "tnau_tomato_wf": ("TNAU Agritech Portal", "SAU", "Tomato - Whitefly (Bemisia tabaci), vector of tomato leaf curl",
                       "https://agritech.tnau.ac.in/crop_protection/tomato/tomato_4.html"),
    "tnau_chilli_pm": ("TNAU Agritech Portal", "SAU", "Chilli - Powdery mildew (Leveillula taurica)",
                       "https://agritech.tnau.ac.in/crop_protection/chilli_diseases_3.html"),
    "tnau_chilli_pests": ("TNAU Agritech Portal", "SAU", "Chillies: pests and diseases",
                          "https://agritech.tnau.ac.in/crop_protection/crop_prot_crop_insect-veg_chillies_pest&disease.html"),
    "tnau_banana_sig": ("TNAU Agritech Portal", "SAU", "Banana diseases - Yellow sigatoka (Mycosphaerella musicola)",
                        "https://agritech.tnau.ac.in/crop_protection/banana_diseases/crop_prot_crop%20diseases_fruits_banana_8.html"),
    "tnau_mango_pm": ("TNAU Agritech Portal", "SAU", "Mango - Powdery mildew (Oidium mangiferae)",
                      "https://agritech.tnau.ac.in/crop_protection/mango_2.html"),
    "tnau_papaya_prsv": ("TNAU Agritech Portal", "SAU", "Papaya - Papaya ring spot virus",
                         "https://agritech.tnau.ac.in/crop_protection/papaya_diseases_3.html"),
    "cpri": ("ICAR-Central Potato Research Institute, Shimla (S. Sharma)", "ICAR",
             "Scheduling fungicide applications for economic management of late blight using Indo-Blightcast model (Potato Journal 46(2))",
             "https://epubs.icar.org.in/index.php/PotatoJ/article/view/100519"),
}


def src(key, section):
    publisher, kind, title, url = S[key]
    return {"publisher": publisher, "publisher_type": kind, "title": title, "url": url, "accessed_on": ACCESSED, "section": section}


def review(quote, extra=""):
    note = f"Source line: '{quote}'. Dose copied as stated, no conversion. PHI and water volume not stated in the source unless shown."
    note += " No CIB&RC/DPPQS drone approval found, so approved_for_drone=false. Check the current CIB&RC label for this crop and target before verifying."
    if extra:
        note += " " + extra
    return {"status": "pending_review", "reviewed_by": None, "reviewed_on": None, "notes": note}


def slug(value):
    return re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")


def chem(crop, condition, target_type, ai, form, lo, hi, unit, source, section, quote, extra=""):
    return {"id": f"{slug(crop)}.{slug(condition)}.{slug(ai)}.{slug(form)}", "type": "chemical", "target_condition": condition,
            "target_type": target_type, "product": {"active_ingredient": ai, "formulation": form, "trade_name": None, "cib_rc_registration_no": None},
            "label_dose": {"min": lo, "max": hi, "unit": unit, "water_volume_l_per_ha": None}, "phi_days": None,
            "approved_for_drone": False, "drone_approval": None, "sources": [src(source, section)], "review": review(quote, extra)}


def steps(crop, condition, target_type, name, items, source, section, quote):
    return {"id": f"{slug(crop)}.{slug(condition)}.non_chemical.{name}", "type": "non_chemical", "target_condition": condition,
            "target_type": target_type, "approved_for_drone": False, "drone_approval": None, "steps": items,
            "sources": [src(source, section)], "review": review(quote)}


VIRUS = "Viral disease: there is no chemical cure for infected plants; the chemical controls the insect vector only."

ENTRIES = {
    "Rice": [
        chem("Rice", "Blast", "disease", "Tricyclazole", "75 WP", 500, 500, "g/ha", "tnau_8", "Rice - Blast - main field, chemical", "Tricyclozole 75 WP @ 500g/ha"),
        chem("Rice", "Blast", "disease", "Carbendazim", "50 WP", 500, 500, "g/ha", "tnau_8", "Rice - Blast - main field, chemical", "Carbendazim 50WP @ 500g/ha"),
        chem("Rice", "Blast", "disease", "Azoxystrobin", "25 SC", 500, 500, "ml/ha", "tnau_8", "Rice - Blast - main field, chemical", "Azoxystrobin 25 SC @ 500 ml/ha"),
        chem("Rice", "Tungro", "disease", "Thiamethoxam", "25 WDG", 100, 100, "g/ha", "tnau_8", "Rice - Tungro - vector control, main field",
             "Thiamethoxam 25 WDG 100g/ha ... at 15 and 30 days after transplanting", VIRUS + " Vector: green leafhopper."),
        chem("Rice", "Tungro", "disease", "Imidacloprid", "17.8 SL", 100, 100, "ml/ha", "tnau_8", "Rice - Tungro - vector control, main field",
             "Imidacloprid 17.8 SL 100ml/ha at 15 and 30 days after transplanting", VIRUS + " Vector: green leafhopper."),
        steps("Rice", "Tungro", "disease", "rogue_infected_plants", ["If tungro is noticed in the early stages of the crop, remove the infected plants immediately and repeat the vector spray."],
              "cpps_2023_10", "Rice", "If tungro disease or grassy stunt is noticed in the early stages of crop, remove the infected plants immediately and repeat the spray"),
        chem("Rice", "White Stem Borer", "pest", "Flubendiamide", "20% WG", 50, 50, "g/acre", "cpps_2025_07", "Paddy - stem borer",
             "flubendiamide 20%WG 50g/ac", "The source says 'stem borer' without naming the species; confirm it applies to white stem borer."),
        chem("Rice", "White Stem Borer", "pest", "Cartap hydrochloride", "50% SP", 400, 400, "g/acre", "cpps_2025_07", "Paddy - stem borer",
             "cartap hydrochloride 50% SP 400 gram/ac", "The source says 'stem borer' without naming the species; confirm it applies to white stem borer."),
    ],
    "Maize": [
        chem("Maize", "Turcicum Leaf Blight", "disease", "Propiconazole", "25% EC", 250, 250, "ml/ha", "cpps_2023_12", "Maize - Turcicum leaf blight",
             "spraying of mancozeb @ 1 kg / ha or propiconazole 25% EC 250 ml / ha on 35 and 50 DAS"),
        chem("Maize", "Sorghum Downy Mildew", "disease", "Metalaxyl + Mancozeb", "WP", 1000, 1000, "g/ha", "iimr_tn", "Downy mildew or Crazy Top (Peronosclerospora sorghi)",
             "Spray metalaxyl + mancozeb @ 1000 g or mancozeb 1000 g/ha at 20 days after sowing"),
        chem("Maize", "Sorghum Downy Mildew", "disease", "Mancozeb", "75 WP", 1000, 1000, "g/ha", "iimr_tn", "Downy mildew or Crazy Top (Peronosclerospora sorghi)",
             "Spray metalaxyl + mancozeb @ 1000 g or mancozeb 1000 g/ha at 20 days after sowing"),
        steps("Maize", "Sorghum Downy Mildew", "disease", "rogue_and_resistant_hybrid", ["Sow a resistant hybrid.", "Rogue out downy mildew infected plants."],
              "iimr_tn", "Downy mildew or Crazy Top (Peronosclerospora sorghi)", "Sow resistant hybrid ... Rogue out downy mildew infected plants"),
        chem("Maize", "Rust", "disease", "Mancozeb", "75 WP", 2, 2, "g/L", "iimr_ka", "Common Rust", "Spray 2g Mancozeb 75 WP per liter water and repeat the same spray after 10 days"),
        chem("Maize", "Rust", "disease", "Hexaconazole", "5 EC", 1, 1, "ml/L", "iimr_ka", "Common Rust", "35-50 days after sowing spray the crop with 1 ml Hexaconazole 5 EC ... per liter of water"),
        chem("Maize", "Curvularia Leaf Spot", "disease", "Mancozeb", "75 WP", 1, 1, "kg/ha", "cpps_2024_12", "Maize - leaf spot and leaf blight",
             "leaf spot and leaf blight ... can be managed by foliar spraying with mancozeb 75WP @ 1 kg/ha", "The source says 'leaf spot' for maize without naming Curvularia; confirm."),
        chem("Maize", "Fall Armyworm", "pest", "Emamectin benzoate", "5 SG", 0.4, 0.4, "g/L", "cpps_2023_08", "Maize - Fall armyworm, tasseling and cob formation stage",
             "Spinetoram 11.70 SC @ 0.5 ml/lit (or) emamectin benzoate 5 SG @ 0.4 g/lit on need basis"),
        chem("Maize", "Fall Armyworm Symptoms", "pest", "Spinetoram", "11.70 SC", 0.5, 0.5, "ml/L", "cpps_2023_08", "Maize - Fall armyworm, tasseling and cob formation stage",
             "Spinetoram 11.70 SC @ 0.5 ml/lit (or) emamectin benzoate 5 SG @ 0.4 g/lit on need basis", "Applies when the photo shows fall armyworm feeding damage."),
        chem("Maize", "Fall Armyworm Symptoms", "pest", "Emamectin benzoate", "5 SG", 0.4, 0.4, "g/L", "cpps_2023_08", "Maize - Fall armyworm, tasseling and cob formation stage",
             "Spinetoram 11.70 SC @ 0.5 ml/lit (or) emamectin benzoate 5 SG @ 0.4 g/lit on need basis", "Applies when the photo shows fall armyworm feeding damage."),
    ],
    "Tomato": [
        chem("Tomato", "Early Blight", "disease", "Mancozeb", "75% WP", 2, 2, "g/L", "cpps_2023_08", "Tomato - early blight", "spray Mancozeb 75% WP @ 2 g/ lit of water, twice at weekly intervals"),
        chem("Tomato", "Early Blight", "disease", "Azoxystrobin", "23% SC", 200, 200, "ml/acre", "tnau_tomato_eb", "Integrated Disease Management", "Azoxystrobin 23% SC @ 200 ml/acre"),
        chem("Tomato", "Late Blight", "disease", "Cyazofamid", "34.5% SC", 80, 80, "ml/acre", "tnau_tomato_lb", "Management", "Cyazofamid 34.5% SC @ 80 ml/acre"),
        chem("Tomato", "Late Blight", "disease", "Azoxystrobin", "23% SC", 200, 200, "ml/acre", "tnau_tomato_lb", "Management", "Azoxystrobin 23% SC @ 200 ml/acre"),
        chem("Tomato", "Leaf Curl Virus", "disease", "Imidacloprid", "17.8 SL", 0.3, 0.3, "ml/L", "cpps_2023_08", "Tomato - whitefly",
             "For the managemet of whitefly Yellow sticky trap@ 5 nos/acre and spray of Imidacloprid 17.8 SL @ 0.3 ml/lit", VIRUS + " Vector: whitefly."),
        steps("Tomato", "Leaf Curl Virus", "disease", "vector_and_roguing",
              ["Uproot and destroy plants showing leaf curl.", "Remove the alternate weed host Abutilon indicum.", "Use yellow sticky traps at 12/ha to attract and kill whiteflies.",
               "Use nitrogen and irrigation judiciously."], "tnau_tomato_wf", "Whitefly - management", "Uproot and destroy the diseased leaf curl plants"),
    ],
    "Potato": [
        chem("Potato", "Late Blight", "disease", "Mancozeb", "75 WP", 0.25, 0.25, "%", "cpri", "Treatments",
             "Mancozeb (@ 0.25%) was sprayed prophylactically", "Prophylactic (before disease) spray in an ICAR-CPRI trial."),
        chem("Potato", "Late Blight", "disease", "Cymoxanil + Mancozeb", "8% + 64% WP", 0.3, 0.3, "%", "cpri", "Treatments",
             "at onset of disease, translaminar/systemic fungicides (cymoxanil + mancozeb @ 0.3% ...) were applied", "Spray at the onset of disease."),
    ],
    "Chilli": [
        chem("Chilli", "Powdery Mildew", "disease", "Wettable sulphur", "WP", 3, 3, "g/L", "tnau_chilli_pm", "Management",
             "Spray wettable sulphur @ 3 g/l or carbendazim @ 1 g/l three sprays at 15 days interval"),
        chem("Chilli", "Powdery Mildew", "disease", "Carbendazim", "50 WP", 1, 1, "g/L", "tnau_chilli_pm", "Management",
             "Spray wettable sulphur @ 3 g/l or carbendazim @ 1 g/l three sprays at 15 days interval", "Formulation strength not stated in the source line; confirm."),
        chem("Chilli", "Cercospora Leaf Spot", "disease", "Mancozeb", "75 WP", 1, 1, "kg/ha", "cpps_2024_03", "Chilli - leaf spot",
             "Foliar spraying of mancozeb 75 WP @ 1 kg/ha or copper oxychloride 50 WP @ 1.25 kg/ha", "The source says 'leaf spot'; confirm it covers Cercospora leaf spot."),
        chem("Chilli", "Cercospora Leaf Spot", "disease", "Copper oxychloride", "50 WP", 1.25, 1.25, "kg/ha", "cpps_2024_03", "Chilli - leaf spot",
             "Foliar spraying of mancozeb 75 WP @ 1 kg/ha or copper oxychloride 50 WP @ 1.25 kg/ha", "The source says 'leaf spot'; confirm it covers Cercospora leaf spot."),
        chem("Chilli", "Thrips", "pest", "Imidacloprid", "17.8% SL", 3, 3, "ml/10L", "tnau_chilli_pests", "Chilli thrips (Scirtothrips dorsalis)", "Imidacloprid 17.8 % SL 3.0 ml/10 lit."),
        chem("Chilli", "Mites", "pest", "Spiromesifen", "22.9% SC", 5, 5, "ml/10L", "tnau_chilli_pests", "Yellow mite (Polyphagotarsonemus latus)", "Spiromesifen 22.9 % SC 5.0 ml/10 lit."),
    ],
    "Onion": [
        chem("Onion", "Thrips", "pest", "Dimethoate", "30 EC", 13, 13, "ml/10L", "cpps_2024_03", "Onion - thrips", "To manage thrips, spray any one of the following insecticides, dimethoate 30 EC @ 13 ml/10 lit."),
        chem("Onion", "Iris Yellow Spot Virus", "disease", "Dimethoate", "30 EC", 13, 13, "ml/10L", "cpps_2024_03", "Onion - thrips",
             "To manage thrips, spray any one of the following insecticides, dimethoate 30 EC @ 13 ml/10 lit.", VIRUS + " Vector: onion thrips; the source line is for thrips."),
    ],
    "Groundnut": [
        chem("Groundnut", "Rust", "disease", "Mancozeb", "75 WP", 1000, 1000, "g/ha", "tnau_8", "Groundnut - Rust - disease management", "Mancozeb 1000g /ha or Chlorothalonil 1000g /ha"),
        chem("Groundnut", "Rust", "disease", "Chlorothalonil", "75 WP", 1000, 1000, "g/ha", "tnau_8", "Groundnut - Rust - disease management", "Mancozeb 1000g /ha or Chlorothalonil 1000g /ha"),
        chem("Groundnut", "Rust", "disease", "Wettable sulphur", "80 WP", 2500, 2500, "g/ha", "tnau_8", "Groundnut - Rust - disease management", "Wettable sulphur 2500g /ha"),
        chem("Groundnut", "Tikka Leaf Spot", "disease", "Carbendazim", "50 WP", 500, 500, "g/ha", "tnau_8", "Groundnut - early and late leaf spot",
             "Carbendazim 500 g/ha or Mancozeb 1000 g/ha or Chlorothalonil 1000 g/ha"),
        chem("Groundnut", "Tikka Leaf Spot", "disease", "Mancozeb", "75 WP", 1000, 1000, "g/ha", "tnau_8", "Groundnut - early and late leaf spot",
             "Carbendazim 500 g/ha or Mancozeb 1000 g/ha or Chlorothalonil 1000 g/ha"),
        chem("Groundnut", "Leaf Miner", "pest", "Quinalphos", "25 EC", 1400, 1400, "ml/ha", "cpps_2023_08", "Groundnut - leaf miner",
             "Set up light trap between 6 and 11 pm at ground level. Spray methyl demeton 25 EC 1000 ml/ha or Quinalphos 25 EC 1400 ml/ha"),
        chem("Groundnut", "Leaf Miner", "pest", "Methyl demeton", "25 EC", 1000, 1000, "ml/ha", "cpps_2023_08", "Groundnut - leaf miner",
             "Spray methyl demeton 25 EC 1000 ml/ha or Quinalphos 25 EC 1400 ml/ha"),
    ],
    "Black gram": [
        chem("Black gram", "Powdery Mildew", "disease", "Carbendazim", "50 WP", 500, 500, "g/ha", "cpps_2024_02", "Diseases in black gram, greengram and pigeonpea - powdery mildew",
             "spray carbendazim 50WP @ 500 g/ha or hexaconazole 5EC @ 500 ml/lit or wettable sulphur 80WP @ 1.25 kg/ha"),
        chem("Black gram", "Powdery Mildew", "disease", "Wettable sulphur", "80 WP", 1.25, 1.25, "kg/ha", "cpps_2024_02", "Diseases in black gram, greengram and pigeonpea - powdery mildew",
             "wettable sulphur 80WP @ 1.25 kg/ha"),
        chem("Black gram", "Anthracnose", "disease", "Carbendazim", "50 WP", 200, 200, "g/acre", "cpps_2023_10", "Pulses - anthracnose",
             "spray Carbendazim 50 WP @ 200 g/ac or Mancozeb 75 WP @ 200 g/ac"),
        chem("Black gram", "Anthracnose", "disease", "Mancozeb", "75 WP", 200, 200, "g/acre", "cpps_2023_10", "Pulses - anthracnose",
             "spray Carbendazim 50 WP @ 200 g/ac or Mancozeb 75 WP @ 200 g/ac"),
        chem("Black gram", "Mosaic Virus", "disease", "Acetamiprid", "20 SP", 250, 250, "g/ha", "cpps_2024_03", "Pulses - yellow mosaic (whitefly vector)",
             "Need based spraying of acetamiprid 20 SP @ 250g/ha or thiomethoxam 25 WG @ 175g/ha or imidacloprid 17.8 SL @ 250 ml/ha", VIRUS + " Vector: whitefly (yellow mosaic)."),
        chem("Black gram", "Mosaic Virus", "disease", "Imidacloprid", "17.8 SL", 250, 250, "ml/ha", "cpps_2024_03", "Pulses - yellow mosaic (whitefly vector)",
             "imidacloprid 17.8 SL @ 250 ml/ha", VIRUS + " Vector: whitefly (yellow mosaic)."),
        steps("Black gram", "Mosaic Virus", "disease", "rogue_infected_plants", ["Rogue out infected plants up to 25 days after planting."],
              "cpps_2025_06", "General integrated management strategy (yellow mosaic)", "Rogue out of infected plants upto 25 days after planting for the management of yellow mosaic disease"),
        chem("Black gram", "Leaf Crinkle Virus", "disease", "Dimethoate", "30 EC", 500, 500, "ml/ha", "tnau_8", "Yellow mosaic and Leaf Crinkle",
             "Spray methyl demeton 25 EC 500 ml/ha or dimethoate 30 EC 500 ml/ha", VIRUS),
        chem("Black gram", "Leaf Crinkle Virus", "disease", "Methyl demeton", "25 EC", 500, 500, "ml/ha", "tnau_8", "Yellow mosaic and Leaf Crinkle",
             "Spray methyl demeton 25 EC 500 ml/ha or dimethoate 30 EC 500 ml/ha", VIRUS),
    ],
    "Banana": [
        chem("Banana", "Sigatoka Leaf Spot", "disease", "Propiconazole", "25 EC", 0.1, 0.1, "%", "tnau_banana_sig", "Yellow sigatoka - management",
             "Spray 3 times with Carbendazim 0.1 per cent or Propicanozole 0.1 % or Mancozeb 0.25% and teepol (sticking agent) at 10-15 days interval", "Formulation strength not stated; confirm."),
        chem("Banana", "Sigatoka Leaf Spot", "disease", "Carbendazim", "50 WP", 0.1, 0.1, "%", "tnau_banana_sig", "Yellow sigatoka - management",
             "Spray 3 times with Carbendazim 0.1 per cent ... at 10-15 days interval", "Formulation strength not stated; confirm."),
        chem("Banana", "Sigatoka Leaf Spot", "disease", "Mancozeb", "75 WP", 0.25, 0.25, "%", "tnau_banana_sig", "Yellow sigatoka - management",
             "Mancozeb 0.25% and teepol (sticking agent) at 10-15 days interval", "Formulation strength not stated; confirm."),
    ],
    "Mango": [
        chem("Mango", "Powdery Mildew", "disease", "Wettable sulphur", "WP", 0.2, 0.2, "%", "tnau_mango_pm", "Management",
             "spray with Wettable sulphur (0.2%), (or) Carbendazim (0.1%)", "First spray soon after flowering, second 15 days later."),
        chem("Mango", "Powdery Mildew", "disease", "Carbendazim", "50 WP", 0.1, 0.1, "%", "tnau_mango_pm", "Management",
             "spray with Wettable sulphur (0.2%), (or) Carbendazim (0.1%)", "Formulation strength not stated; confirm."),
        chem("Mango", "Anthracnose", "disease", "Mancozeb", "75 WP", 2, 2, "g/L", "cpps_2024_03", "Mango - anthracnose",
             "mancozeb 75 WP @ 2 g/l ... as pre-harvest spray, three times at 15 days interval"),
        chem("Mango", "Anthracnose", "disease", "Carbendazim", "50 WP", 1, 1, "g/L", "cpps_2024_03", "Mango - anthracnose",
             "carbendazim 50 WP @ 1 g/l ... as pre-harvest spray, three times at 15 days interval"),
    ],
    "Brinjal": [
        chem("Brinjal", "Shoot and Fruit Borer", "pest", "Azadirachtin", "1.0% EC (10000 ppm)", 3, 3, "ml/L", "cpps_2024_03", "Brinjal - shoot and fruit borer",
             "Spraying of Neem Seed Kernel Extract 5% (25 kg of kernel/ha) (or) azadirachtin 1.0% EC (10000 ppm) 3 ml/lit."),
        steps("Brinjal", "Shoot and Fruit Borer", "pest", "remove_damaged_parts", ["Remove and destroy the affected terminal shoots and fruits showing bore holes.",
              "Spray Neem Seed Kernel Extract 5% (25 kg of kernel/ha)."], "cpps_2024_03", "Brinjal - shoot and fruit borer",
              "Remove and destroy the affected terminal shoots and fruits showing bore holes"),
    ],
    "Papaya": [
        steps("Papaya", "Papaya Ring Spot Virus", "disease", "prevention_and_roguing",
              ["Raise papaya seedlings under insect-proof conditions.", "Plant disease-free seedlings.", "Raise sorghum or maize as a barrier crop before planting papaya.",
               "Rogue out affected plants immediately on noticing symptoms.", "Do not raise cucurbits around the field."],
              "tnau_papaya_prsv", "Management", "Rogue out affected plants immediately on noticing symptoms"),
    ],
}


def main():
    added = 0
    for crop, entries in ENTRIES.items():
        path = KB / f"{slug(crop)}.json"
        doc = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"schema_version": 1, "crop": crop, "entries": []}
        existing = {e["id"] for e in doc["entries"]}
        for entry in entries:
            if entry["id"] in existing:
                continue
            doc["entries"].append(entry); existing.add(entry["id"]); added += 1
        path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"added {added} entries")


if __name__ == "__main__":
    main()
