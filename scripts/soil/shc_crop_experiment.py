"""Crop-suggestion model from Soil Health Card values (Pune SHC dataset, Mendeley 6n3jjhncbp, CC BY 4.0).

Each soil card lists several crops, so this is multi-label: for each crop, "is it listed on this card?".
Honest evaluation: cards are grouped, and the main test leaves out whole villages the model never saw.
"""
import json, sys
import numpy as np, pandas as pd
from sklearn.model_selection import GroupKFold, KFold, LeaveOneGroupOut
from sklearn.ensemble import RandomForestClassifier, ExtraTreesClassifier, HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.neighbors import KNeighborsClassifier
from sklearn.multioutput import MultiOutputClassifier
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import make_pipeline

df = pd.read_csv("cards.csv")
df["village"] = df["village"].fillna("unknown")
LEVEL = {"VL": 0, "L": 1, "M": 2, "H": 3, "VH": 4}
X = pd.DataFrame({"ph": df.ph, "oc": df.oc, "n": df.n_kg_ha})
for c in ["p", "k", "s", "zn", "b", "fe", "mn", "cu"]:
    X[c] = df[c].map(LEVEL)
X = X.astype(float).values
crops = sorted({c for s in df.crops for c in s.split(";")})
Y = np.array([[c in s.split(";") for c in crops] for s in df.crops], dtype=int)
groups = df.village.values

def topk_metrics(Ytrue, scores, k=3):
    """precision@k: of the k crops we suggest, how many the card lists. hit@1: is our first pick on the card."""
    order = np.argsort(-scores, axis=1)
    p = np.mean([Ytrue[i, order[i, :k]].mean() for i in range(len(Ytrue))])
    h = np.mean([Ytrue[i, order[i, 0]] for i in range(len(Ytrue))])
    return round(float(p), 3), round(float(h), 3)

def scores_of(model, Xtr, Ytr, Xte):
    out = np.zeros((len(Xte), Ytr.shape[1]))
    for j in range(Ytr.shape[1]):
        if Ytr[:, j].min() == Ytr[:, j].max():
            out[:, j] = Ytr[0, j]; continue
        m = model(); m.fit(Xtr, Ytr[:, j]); out[:, j] = m.predict_proba(Xte)[:, 1]
    return out

MODELS = {
    "baseline_most_common": None,
    "logistic": lambda: make_pipeline(StandardScaler(), LogisticRegression(max_iter=2000, C=1.0)),
    "knn5": lambda: make_pipeline(StandardScaler(), KNeighborsClassifier(5)),
    "random_forest": lambda: RandomForestClassifier(300, min_samples_leaf=2, random_state=0),
    "extra_trees": lambda: ExtraTreesClassifier(300, min_samples_leaf=2, random_state=0),
    "grad_boost": lambda: HistGradientBoostingClassifier(max_depth=3, learning_rate=0.05, max_iter=200, random_state=0),
}

def evaluate(splitter, use_groups):
    res = {}
    for name, model in MODELS.items():
        S = np.zeros(Y.shape)
        for tr, te in splitter.split(X, Y, groups if use_groups else None):
            if model is None:
                S[te] = Y[tr].mean(axis=0)
            else:
                S[te] = scores_of(model, X[tr], Y[tr], X[te])
        res[name] = topk_metrics(Y, S)
    return res

results = {
    "cards": len(df), "crops": crops, "villages": sorted(set(groups)),
    "random_5fold_cards (optimistic: same villages in train and test)": evaluate(KFold(5, shuffle=True, random_state=0), False),
    "leave_one_village_out (honest: new place)": evaluate(LeaveOneGroupOut(), True),
}
print(json.dumps(results, indent=1))
json.dump(results, open("results.json", "w"), indent=1)
