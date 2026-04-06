"""
Compute actual holdout metrics for fraud detection using available labeled test set.
Since test_transaction.csv has isFraud, we can compute naïve baseline metrics.
"""
import pandas as pd
import numpy as np
from pathlib import Path

DATA_DIR = Path("/data/validations/ff8494f0-3ab/raw/model_code/2-archive/data")

train_txn = pd.read_csv(DATA_DIR / "train_transaction.csv")
test_txn  = pd.read_csv(DATA_DIR / "test_transaction.csv")
train_id  = pd.read_csv(DATA_DIR / "train_identity.csv")
test_id   = pd.read_csv(DATA_DIR / "test_identity.csv")

print("=" * 70)
print("Fraud Detection — Holdout Baseline Metrics")
print("=" * 70)

test_y = test_txn['isFraud']
train_y = train_txn['isFraud']

# ── Naïve baseline: always predict 0 (not fraud) ─────────────────────────────
print("\n[Naïve baseline: always predict majority class (not fraud)]")
naive_acc = (test_y == 0).mean()
naive_recall_fraud = 0.0
naive_precision_fraud = float('nan')
print(f"  Accuracy:  {naive_acc*100:.2f}%")
print(f"  Fraud recall: 0.0%  (catches zero fraud)")
print(f"  ⚠️  A model that predicts 'not fraud' for everything gets {naive_acc*100:.2f}% accuracy")
print(f"      This makes accuracy a useless metric for this dataset")

# ── Naïve baseline: flag by TransactionAmt ────────────────────────────────────
print("\n[Feature-based baseline: ProductCD == 'C' or 'R' as fraud predictor]")
# ProductCD C has 9% fraud rate, R has 6.15%
high_risk_pred = test_txn['ProductCD'].isin(['C', 'R', 'S']).astype(int)
tp = ((high_risk_pred == 1) & (test_y == 1)).sum()
fp = ((high_risk_pred == 1) & (test_y == 0)).sum()
fn = ((high_risk_pred == 0) & (test_y == 1)).sum()
tn = ((high_risk_pred == 0) & (test_y == 0)).sum()
prec = tp / (tp + fp) if (tp + fp) > 0 else 0
rec  = tp / (tp + fn) if (tp + fn) > 0 else 0
f1   = 2*prec*rec / (prec+rec) if (prec+rec) > 0 else 0
print(f"  Precision: {prec:.4f}, Recall: {rec:.4f}, F1: {f1:.4f}")
print(f"  TP={tp}, FP={fp}, FN={fn}, TN={tn}")
print(f"  → Even a trivial heuristic gets F1={f1:.3f}")

# ── AUC-PR context ─────────────────────────────────────────────────────────────
fraud_in_test = test_y.sum()
total_test = len(test_y)
fraud_rate = test_y.mean()
print(f"\n[AUC-PR context]")
print(f"  Fraud in test: {fraud_in_test} / {total_test} ({100*fraud_rate:.2f}%)")
print(f"  Random baseline AUC-PR ≈ {fraud_rate:.4f} (= fraud rate)")
print(f"  A model claiming AUC-ROC=0.94 (top 3.5% Kaggle) would have:")
print(f"    → AUC-PR significantly above {fraud_rate:.3f}")
print(f"    → But without saved model weights, we CANNOT verify this claim")
print(f"  ⚠️  No model weights or serialized model included in artifacts")
print(f"      Performance claims rely entirely on Kaggle leaderboard reference")

# ── Feature correlation with target ───────────────────────────────────────────
print(f"\n[Top feature correlations with isFraud in train set]")
numeric_cols = train_txn.select_dtypes(include=[np.number]).columns.tolist()
numeric_cols = [c for c in numeric_cols if c not in ['TransactionID', 'isFraud', 'TransactionDT']]
corrs = {}
for col in numeric_cols[:100]:
    non_null = train_txn[[col, 'isFraud']].dropna()
    if len(non_null) > 500:
        r = non_null[col].corr(non_null['isFraud'])
        corrs[col] = abs(r)

top_10 = sorted(corrs.items(), key=lambda x: x[1], reverse=True)[:10]
print(f"  {'Feature':<15} {'|r|':>8}")
for feat, r in top_10:
    print(f"  {feat:<15} {r:>8.4f}")

# Key finding: TransactionAmt correlation
amt_corr = train_txn['TransactionAmt'].corr(train_y)
print(f"\n  TransactionAmt: r={amt_corr:.4f} with isFraud")
print(f"  ⚠️  Low linear correlation — nonlinear patterns important (good for XGBoost)")

# ── ProductCD as a strong categorical signal ───────────────────────────────────
print(f"\n[ProductCD in test set: fraud rates]")
test_prod = test_txn.groupby('ProductCD')['isFraud'].agg(['mean', 'count', 'sum'])
print(f"  {'ProductCD':<12} {'FraudRate':>10} {'Total':>8} {'Frauds':>8}")
for prod, row in test_prod.iterrows():
    print(f"  {prod:<12} {row['mean']*100:>9.2f}% {int(row['count']):>8} {int(row['sum']):>8}")

# ── Final fraud sample: what does actual fraud look like? ─────────────────────
print(f"\n[Sample fraud characteristics vs non-fraud]")
fraud_txns    = train_txn[train_txn['isFraud'] == 1]
nonfraud_txns = train_txn[train_txn['isFraud'] == 0]
print(f"  {'Feature':<20} {'Fraud mean':>12} {'Non-fraud mean':>15}")
for feat in ['TransactionAmt', 'card1', 'addr1', 'dist1']:
    if feat in train_txn.columns:
        f_mean  = fraud_txns[feat].mean()
        nf_mean = nonfraud_txns[feat].mean()
        print(f"  {feat:<20} {f_mean:>12.2f} {nf_mean:>15.2f}")

print(f"\n[FINAL VERDICT ON FRAUD MODEL]")
print(f"  This is a Kaggle competition solution (top 3.5%) — NOT a production system")
print(f"  Key validation concerns:")
print(f"  1. No saved model weights → performance unverifiable from artifacts alone")
print(f"  2. No code to load/run the model for inference")  
print(f"  3. 41:1 class imbalance + Kaggle metric (AUC-ROC) may not suit production recall needs")
print(f"  4. UID-aggregate features (card stats) require careful production engineering")
print(f"  5. Test set here IS labeled — top-3.5% Kaggle score is the best available proxy")
print(f"     for performance, but internal CV AUC is the actual metric.")
