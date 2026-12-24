# v4 (live) vs v4.1 candidate: same test photos (24 Dec 2026)

v4.1 = v4 fine-tuned for 6 rounds (best: round 4, chosen on validation) on v4's data plus 13,324 "Crop Diseases"
photos (corn, potato, rice, sugarcane, wheat). Licence of those photos was not checked, so v4.1 is not published.
Test photos were never used for training or for choosing the checkpoint.

| Test set | Head | v4 live | v4.1 |
|---|---|---|---|
| Frozen field photos (407 real farmer photos) | crop accuracy / macro F1 | 90.4% / 0.606 | 90.2% / 0.578 |
| | healthy vs unhealthy accuracy / F1 | 88.9% / 0.779 | 87.7% / 0.759 |
| | disease accuracy / F1 (294) | 78.9% / 0.727 | 79.3% / 0.736 |
| Earlier external test (4,575) | crop / health F1 / disease F1 | 92.1% / 0.965 / 0.945 | 92.2% / 0.964 / 0.941 |
| New photos, held out (1,993) | disease accuracy | 44.6% | 96.0% |
| | wheat disease | 6.9% | 100% |
| | potato disease | 68.4% | 100% |
| | rice disease | 30.2% | 90.5% |
| | maize disease | 65.4% | 96.4% |

The new-photo test comes from the same collection as the training photos (similar backgrounds), so those scores
are optimistic for real fields. On real farmer photos v4.1 is about level with v4 (disease slightly up, crop and
health slightly down, differences of a few photos). Decision: v4 stays live; v4.1 kept as a candidate until it is
checked on real field photos of wheat, sugarcane and potato and the licence is confirmed.
