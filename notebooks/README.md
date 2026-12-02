# Shrimply Smart ML notebooks

Open this folder in VS Code or Jupyter, select **Python 3 (ipykernel)**, and choose **Run All**. Charts appear in the notebooks. These notebooks read local project files and do not require a database connection.

| Notebook | What it shows | Website status |
| --- | --- | --- |
| `01_feeding_model_used_by_website.ipynb` | Saved feeding Random Forest, historical held-out scores, feature importance, one tree | Loaded by Feeding recommendations |
| `02_growth_model_used_by_website.ipynb` | Saved growth Random Forest, Batch 16 held-out scores, feature importance, one tree | Loaded by growth predictions |
| `03_calapan_weather_training_not_live_site.ipynb` | Calapan weather training results and predictions against historical test data | Research result; not verified as the live Weather page model |

Running the notebooks displays figures; it does not change the database or retrain website models. The Weather page uses the backend weather endpoint and external weather services. A separate water-quality classifier exists in the backend, but its notebook is no longer in this folder.

**For presentation:** Random Forest models use trees, not epochs. Weather training compared gradient boosting (rounds) and a neural network (epochs). MAE is average error in the target unit. R-squared (R2) measures fit, not percent accuracy.
