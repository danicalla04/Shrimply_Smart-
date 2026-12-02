# Shrimply Smart ML notebooks

Open this folder in VS Code or Jupyter, select **Python 3 (ipykernel)**, and choose **Run All**. The charts appear inside each notebook. Each notebook finds the project files from this folder, so no database connection is needed.

| Notebook | What it shows | Website status |
| --- | --- | --- |
| `01_feeding_model_used_by_website.ipynb` | Saved feed Random Forest, recorded held-out scores, feature importance, one tree | Loaded by the Feeding recommendation backend |
| `02_growth_model_used_by_website.ipynb` | Saved growth Random Forest, recorded held-out scores, feature importance, one tree | Loaded by the Growth prediction backend |
| `03_water_quality_model_used_by_backend.ipynb` | Saved water-quality classifier, recorded validation scores, feature importance, one tree | Used as extra diagnostic metadata when all four sensors are valid; Settings ranges determine the visible Good/Poor status |
| `04_calapan_weather_training_not_live_site.ipynb` | Saved Calapan weather model results and predictions against historical test data | Research/training result; the current Weather page fetches Open-Meteo forecasts directly |

The saved model files and source data remain in their original folders. Running the notebooks reads them and displays figures; it does not change the database or retrain the website models. The weather notebook loads the saved weather model to reproduce a historical prediction chart, but it does not mean that model is serving the website.

**For presentation:** Random Forest models have trees, not epochs. The weather training compared gradient boosting (rounds) and a neural network (epochs). MAE is average error in the target's unit. R² is a fit score, not percent accuracy. The water-quality accuracy comes from its training dataset and should not be presented as measured live-pond accuracy.
