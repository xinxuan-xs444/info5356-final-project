"""Reproduce the survey statistics in the final report.  Run: python data/analyze_survey.py"""
import csv, pathlib
import numpy as np
from scipy import stats

here = pathlib.Path(__file__).parent
rows = list(csv.DictReader(open(here / "survey_responses.csv")))
items = [k for k in rows[0] if k != "respondent"]
A = np.array([[float(r[i]) if r[i] else np.nan for i in items] for r in rows])
DIMS = {
    "Warmth (5 items, without Organic)": ["Happy", "Feeling", "Social", "Compassionate", "Emotional"],
    "Competence": ["Capable", "Responsive", "Interactive", "Reliable", "Competent", "Knowledgeable"],
    "Discomfort": ["Scary", "Strange", "Awkward", "Dangerous", "Awful", "Aggressive"],
}
print("Item means (1-7):")
for j in np.argsort(-np.nanmean(A, axis=0)):
    c = A[:, j][~np.isnan(A[:, j])]
    print(f"  {items[j]:<14} M={c.mean():.2f} SD={c.std(ddof=1):.2f} n={len(c)}")
score = {}
print("\nDimensions:")
for name, L in DIMS.items():
    X = A[:, [items.index(i) for i in L]]
    s = score[name] = np.nanmean(X, axis=1)
    Xc = X[~np.isnan(X).any(axis=1)]; k = Xc.shape[1]
    alpha = k / (k - 1) * (1 - Xc.var(axis=0, ddof=1).sum() / Xc.sum(axis=1).var(ddof=1))
    print(f"  {name:<34} M={s.mean():.2f} SD={s.std(ddof=1):.2f} range={s.min():.2f}-{s.max():.2f} alpha={alpha:.2f}")
c, d, w = score["Competence"], score["Discomfort"], score["Warmth (5 items, without Organic)"]
print("\nH1 competence > discomfort:", stats.wilcoxon(c, d), "mean diff", round((c - d).mean(), 2))
print("Warmth-competence Spearman:", stats.spearmanr(w, c))
back = list(csv.DictReader(open(here / "survey_back_page.csv")))
print("\nBack page (n=%d):" % len(back))
for k in list(back[0])[1:]:
    v = np.array([float(r[k]) for r in back])
    print(f"  {k:<18} M={v.mean():.2f} SD={v.std(ddof=1):.2f} range={v.min():g}-{v.max():g}")
