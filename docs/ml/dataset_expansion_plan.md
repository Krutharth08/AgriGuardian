# V2.1 targeted dataset expansion plan

This is a pre-acquisition audit plan. No external dataset has been downloaded. Do not merge outside images until license terms, labels, provenance, image quality and SHA256 duplicate status have been checked against the V2 ontology.

## Weak classes to target

The fixed test report identifies Mosaic Virus, Papaya Ring Spot Virus and Thrips at 0% F1; Anthracnose at 20%; Leaf Miner at 28.57%; Leaf Curl Virus and Shoot and Fruit Borer at 33.33%; and Powdery Mildew at 46.15%. The source audit further identifies 11 ICAR-only and 9 Digital-Green-only training classes. New data should prioritize source diversity and field/smartphone capture for these classes, with expert-confirmed labels and crop metadata. Audit a small metadata/image sample first; do not ingest multi-gigabyte collections wholesale.

## Candidate sources

| Candidate | Relevance | Access / license | Taxonomy fit and expected value | Decision |
|---|---|---|---|---|
| [ICAR Rice and Maize dataset on AIKosh](https://aikosh.indiaai.gov.in/home/datasets/details/crop_disease_and_insect_pest_image_dataset_for_rice_and_maize.html) | Direct class match for many ICAR-only rice/maize conditions: Bacterial Leaf Blight, False Smut, Leaf Sheath Blight, Leaf Folder, Rice Skipper, stem borers, Maydis/Curvularia/Turcicum Leaf Blight, Sorghum Downy Mildew, Fall Armyworm symptoms and Aphid. | AIKosh lists an ICAR Data Use License, India coverage, open visibility and a 925.91 MB version. Review the actual terms, attribution and model-use rights before reuse or redistribution. | Strong crop/label overlap and stated real-field acquisition. May overlap the current ICAR source; hash and provenance audit first. High potential only for genuinely novel groups. | Audit first; add only verified novel examples. |
| [Digital Green Crop Disease Images](https://huggingface.co/datasets/DigiGreen/Crop_Disease_Images) | Candidate for DG-only weak classes if newer versions contain images absent from V2. | Hugging Face card indicates CC-BY-4.0. Check current files/version, attribution and any source-specific conditions. | Indian field context and useful label overlap. Little value if local V2 already includes the exact images. | Compare card/version and hashes before acquisition. |
| [Indian Rice Disease Dataset (IRDD), IEEE DataPort](https://doi.org/10.21227/4rmf-gd63) | Brown Spot and Healthy only; Brown Spot is not among the weakest classes. | Describes expert-verified West Bengal smartphone field images; page says full dataset is forthcoming and available files require login. Confirm access and reuse terms. | Clean Brown Spot/Healthy mapping, narrow value for the weak-class problem. Could add an external field robustness audit if access is granted. | Defer unless rights/access are clear. |
| [AgriDrone curated dataset](https://huggingface.co/datasets/ashu010/agridrone-data) | Potential overlap with rice disease/pest weaknesses; exact classes require inspection. | 75,010 images / 23.6 GB. Curation layer claims MIT; individual upstream sources retain separate licenses. Audit every upstream license. | High storage and audit cost; mixed origins, possible augmented duplicates, and Indian field status not established. | Do not fetch wholesale; inspect metadata and upstream terms first, then request only a targeted subset. |
| [PlantDoc](https://github.com/pratikkayal/PlantDoc-Dataset) | Some field-context overlap may exist; exact class/crop coverage needs review. | Repository has a CC BY 4.0 license file. Confirm image provenance and any upstream terms. | 2,598 image dataset with partial taxonomy fit; likely exploratory rather than a solution for all weak labels. | Small audit subset only after crop/condition matching. |
| AgriGuardian field/smartphone collection with agronomist verification | Direct opportunity for independently captured examples for weak DG-only conditions and ICAR classes. | Obtain participant permissions and explicit data/model-use rights; no public access assumed. | Highest long-term value if collected to the 24-class ontology with crop, location/site, date, device, symptom stage and adjudication metadata. | Preferred expansion path. |

## Acquisition gate

Record each source URL, version/date, exact license and intended-use permission, attribution, inventory and size, label vocabulary, crop coverage, geography, capture domain, expert-verification status and group IDs. Inspect sample images and compare exact SHA256 digests against all V2 splits before acquiring or using the collection. Resolve aliases explicitly; preserve original labels/source metadata, and do not merge distinct diagnoses such as `Fall Armyworm` and `Fall Armyworm Symptoms` without an ontology decision.

If approved, write a new derived dataset only to `datasets/processed/agri_guardian_v2_1/`, apply global SHA256 group assignment, export leakage audits, and leave V2 splits untouched. Do not treat synthetic images as observations. For sources that prohibit redistribution, retain only permitted references/metadata.

## Reviewed sources

- [AIKosh ICAR dataset listing](https://aikosh.indiaai.gov.in/home/datasets/details/crop_disease_and_insect_pest_image_dataset_for_rice_and_maize.html)
- [Digital Green dataset card](https://huggingface.co/datasets/DigiGreen/Crop_Disease_Images)
- [IRDD on IEEE DataPort](https://doi.org/10.21227/4rmf-gd63)
- [AgriDrone dataset card](https://huggingface.co/datasets/ashu010/agridrone-data)
- [PlantDoc repository and license](https://github.com/pratikkayal/PlantDoc-Dataset)
