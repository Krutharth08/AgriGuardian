# Pune Soil Health Card dataset: crop-suggestion experiment (23 Dec 2026)

**Source:** "Soil Nutrient Dataset for Crop Advice", Mendeley Data, DOI 10.17632/6n3jjhncbp.1, licence CC BY 4.0.
Built from government Soil Health Cards (soilhealth.dac.gov.in): Haveli, Mawal, Indapur, Bhor and Khed (Pune), 2014-2019.
Original zip SHA-256: e43c2a3ba10120e8055c1bb7c2b7d6ddf99b07cb818d7112a92a50dd60e7d8ac (matches Mendeley).

**cards.csv:** the 1,653 spreadsheet rows are 130 distinct soil cards, each repeated once per crop listed on it.
Here each card is one row and `crops` is the list of crops on that card. Nothing was added, changed or synthesised.
SHA-256 of cards.csv: 67574890e8b5ba261a079bef179b2d3f5971132a15e29c4e49da1d3831c80138.

**Result** (precision@3, hit@1 = first suggestion is on the card); see results.json:

| Test | Best model | Most-common-crops baseline |
|---|---|---|
| Random 5-fold over cards (same villages in train and test) | Random forest 0.84 / 0.93 | 0.50 / 0.59 |
| Leave one village out (a new place) | Grad. boost 0.33 / 0.37 | 0.34 / 0.42 |

The crop lists are almost the same for every card in a village, so the high random-split score is the model
recognising the village, not reading the soil. On a village it has not seen, no model beats the baseline.
**Decision: not released in the app.** Crop suggestions stay on the sourced rotation guide (data/soil/crop_guide.json).
A real model needs labels such as crop grown + yield + previous crop per field, from many districts.
