# Feeding and growth model data comparison

Local comparison run on 2026-12-03. This report uses `data of shrimp/all data/All_Batches_Complete_Data.xlsx`, `data of shrimp/SAMPLINGS.xlsx`, the older saved training CSVs, and Calapan Open-Meteo historical weather. The model test holds out Batch 16 so its rows are unseen during training. The local website growth model was updated; the feed candidate was kept separate because its website biomass multiplier has not been recalibrated for the expanded training set.

| Model | Previous saved data | Expanded usable data | Difference |
|---|---:|---:|---:|
| Feeding, five daily slots | 747 days from 9 dated seasons, corresponding to Batches 2, 3, 6, 8–13 | 1,131 days from 14 batches: 2–6, 8–16 | 384 more usable days; 5 more batches |
| Growth, average daily gain | 98 samples from Batches 1–14 | 109 samples from Batches 1–16 | 11 more samples; 2 more batches |

The workbook has no daily feeding rows for Batches 1 and 7. Their separate per-batch workbooks also state that no matching daily feed source was found. They are included in growth training, where sampling records exist. Six Batch 3 totals that conflicted with the five recorded slots were corrected to those slot sums; the raw source remains in `unprocess` for audit. Other feeding rows with missing time-slot amounts or unresolved total conflicts were excluded. The expanded feeding model uses Open-Meteo historical weather for the same dates; 26 source dates were aligned to the dominant batch start date plus DOC minus one day.

For growth, five Batch 15 and six Batch 16 samples passed the model-field checks. One Batch 15 sample lacks DOC. One Batch 16 sample reports 17 g/day ADG at DOC 47, inconsistent with the surrounding weights; both were excluded. No values were invented to replace them.

## Held-out Batch 16 comparison

| Training data | Feed daily total MAE (kg/day; 66 test days) | Growth ADG MAE (g/shrimp/day; 6 test samples) |
|---|---:|---:|
| Older batch selection | 48.592 (9 feeding batches retrained on common weather data) | 0.0776 (Batches 1–14) |
| Expanded selection, excluding Batch 16 | 48.232 (13 feeding batches) | 0.0653 (Batches 1–15) |

These are model predictions before the website's separate biomass adjustment. The weather-aware feeding comparison uses the same features and Random Forest settings for both rows. After the Batch 3 corrections, its error fell by 0.360 kg/day with Batches 4, 5, 14, and 15 added. The completed 14-batch feeding model is saved as a candidate. The current website feeding model remains in place because its existing biomass multiplier would overstate the new model's output: on Batch 16 DOC 69, the candidate's base plan is about 100 kg, but applying the website multiplier would turn it into about 253 kg against a 98.5 kg recorded day. The multiplier needs recalibration before activation.

The growth model improved on the small Batch 16 holdout after Batch 15 was added. Its final local model uses all 109 usable samples from Batches 1–16. Leave-one-batch-out testing over all 16 batches yielded MAE 0.08113 g/day and R² 0.30914. The older 14-batch test yielded MAE 0.07528 and R² 0.33827 on a different set of held-out samples, so those two aggregate scores are not a direct like-for-like comparison.

To reproduce the audit, run `py -3 notebooks/compare_feeding_growth_batches.py`. To retrain the local growth model and feeding candidate, run `py -3 notebooks/train_feeding_growth_1_16.py` from the CAPSTONE2 directory. The feeding candidate is not used by the website.
