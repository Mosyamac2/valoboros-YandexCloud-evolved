"""
Deep-dive analysis: IEEE-CIS Fraud Detection (XGBoost) — bundle ff8494f0-3ab
Reads raw CSVs and computes key quantitative findings.
"""
import sys
import os
import pandas as pd
import numpy as np
from pathlib import Path

DATA_DIR = Path("/data/validations/ff8494f0-3ab/raw/model_code/2-archive/data")

print("=" * 70)
print("IEEE-CIS Fraud Detection — Deep-Dive Quantitative Analysis")
print("=" * 70)

# ── 1. Load data ──────────────────────────────────────────────────────────────
print("\n[1] Loading datasets...")
try:
    train_txn = pd.read_csv(DATA_DIR / "train_transaction.csv")
    test_txn  = pd.read_csv(DATA_DIR / "test_transaction.csv")
    train_id  = pd.read_csv(DATA_DIR / "train_identity.csv")
    test_id   = pd.read_csv(DATA_DIR / "test_identity.csv")
    print(f"  train_transaction: {train_txn.shape}")
    print(f"  test_transaction:  {test_txn.shape}")
    print(f"  train_identity:    {train_id.shape}")
    print(f"  test_id:           {test_id.shape}")
except Exception as e:
    print(f"  ERROR loading data: {e}")
    sys.exit(1)

# ── 2. Target distribution ────────────────────────────────────────────────────
print("\n[2] Target variable: isFraud")
fraud_counts = train_txn['isFraud'].value_counts()
fraud_rate = train_txn['isFraud'].mean()
print(f"  Not fraud (0): {fraud_counts[0]:,}  ({100*(1-fraud_rate):.2f}%)")
print(f"  Fraud     (1): {fraud_counts[1]:,}  ({100*fraud_rate:.2f}%)")
print(f"  ⚠️  Class imbalance ratio: {int(fraud_counts[0]/fraud_counts[1])}:1")

# ── 3. Check test set has isFraud (Kaggle test sets don't) ────────────────────
print("\n[3] Test set label availability:")
if 'isFraud' in test_txn.columns:
    print(f"  test_transaction HAS isFraud column — can compute holdout metrics")
else:
    print(f"  ⚠️  test_transaction has NO isFraud — this is a Kaggle submission set (no ground truth)")
    print(f"  All reported AUC metrics come from train-time CV only, NOT holdout evaluation")

# ── 4. TransactionID overlap (train/test leakage check) ──────────────────────
print("\n[4] TransactionID overlap between train and test:")
train_ids = set(train_txn['TransactionID'])
test_ids  = set(test_txn['TransactionID'])
overlap = train_ids & test_ids
print(f"  Train IDs: {len(train_ids):,}, Test IDs: {len(test_ids):,}, Overlap: {len(overlap)}")
if overlap:
    print(f"  🔴 CRITICAL: {len(overlap)} TransactionIDs appear in BOTH train and test!")
else:
    print(f"  ✅ No TransactionID overlap — clean split")

# ── 5. TransactionDT analysis (temporal leakage) ─────────────────────────────
print("\n[5] TransactionDT (time delta in seconds):")
print(f"  Train range: {train_txn['TransactionDT'].min():,} – {train_txn['TransactionDT'].max():,}")
print(f"  Test  range: {test_txn['TransactionDT'].min():,}  – {test_txn['TransactionDT'].max():,}")

# Convert to days for human readability
train_days = train_txn['TransactionDT'] / 86400
test_days  = test_txn['TransactionDT'] / 86400
print(f"  Train (days): {train_days.min():.1f} – {train_days.max():.1f}")
print(f"  Test  (days): {test_days.min():.1f}  – {test_days.max():.1f}")

# Check temporal overlap
train_max_dt = train_txn['TransactionDT'].max()
test_min_dt  = test_txn['TransactionDT'].min()
if test_min_dt < train_max_dt:
    print(f"  ⚠️  Test period starts BEFORE train ends: overlap = {(train_max_dt - test_min_dt)/86400:.1f} days")
else:
    print(f"  ✅ Test period starts after train ends (gap: {(test_min_dt - train_max_dt)/86400:.1f} days)")

# ── 6. Identity join rate ─────────────────────────────────────────────────────
print("\n[6] Identity join rate:")
train_with_id = train_txn['TransactionID'].isin(train_id['TransactionID']).sum()
test_with_id  = test_txn['TransactionID'].isin(test_id['TransactionID']).sum()
print(f"  Train txn with identity data: {train_with_id:,} / {len(train_txn):,} ({100*train_with_id/len(train_txn):.1f}%)")
print(f"  Test  txn with identity data: {test_with_id:,}  / {len(test_txn):,}  ({100*test_with_id/len(test_txn):.1f}%)")

# ── 7. Missing values in core features ───────────────────────────────────────
print("\n[7] Missing values — core transaction features:")
core_features = ['TransactionAmt', 'ProductCD', 'card1', 'card2', 'card3', 'card4', 'card5', 'card6',
                 'addr1', 'addr2', 'dist1', 'dist2', 'P_emaildomain', 'R_emaildomain']
for f in core_features:
    if f in train_txn.columns:
        miss_pct = 100 * train_txn[f].isna().mean()
        flag = "⚠️ " if miss_pct > 20 else "  "
        print(f"  {flag}{f}: {miss_pct:.1f}% missing")

# ── 8. V-column analysis (Vesta engineered features) ─────────────────────────
print("\n[8] V-column analysis (V1–V339):")
v_cols = [c for c in train_txn.columns if c.startswith('V')]
print(f"  Total V columns: {len(v_cols)}")
v_miss = train_txn[v_cols].isna().mean()
high_miss = (v_miss > 0.9).sum()
med_miss  = ((v_miss > 0.5) & (v_miss <= 0.9)).sum()
low_miss  = (v_miss <= 0.5).sum()
print(f"  V cols > 90% missing: {high_miss}  (essentially useless without imputation)")
print(f"  V cols 50–90% missing: {med_miss}")
print(f"  V cols ≤ 50% missing: {low_miss}")

# V-column correlation with target
print(f"\n  Top 10 V-columns by |Pearson r| with isFraud:")
v_corrs = {}
for v in v_cols[:50]:  # first 50 for speed
    non_null = train_txn[[v, 'isFraud']].dropna()
    if len(non_null) > 1000:
        r = non_null[v].corr(non_null['isFraud'])
        v_corrs[v] = abs(r)
top_v = sorted(v_corrs.items(), key=lambda x: x[1], reverse=True)[:10]
for v, r in top_v:
    print(f"    {v}: r={r:.4f}")

# ── 9. TransactionAmt distribution ───────────────────────────────────────────
print("\n[9] TransactionAmt distribution:")
amt = train_txn['TransactionAmt']
print(f"  Mean:   ${amt.mean():.2f}")
print(f"  Median: ${amt.median():.2f}")
print(f"  P95:    ${amt.quantile(0.95):.2f}")
print(f"  Max:    ${amt.max():.2f}")
print(f"  Skew:   {amt.skew():.2f}  {'⚠️  Highly right-skewed — log transform recommended' if amt.skew() > 5 else ''}")

# Fraud rate by amount bucket
print(f"\n  Fraud rate by TransactionAmt bucket:")
bins = [0, 50, 100, 200, 500, 1000, float('inf')]
labels = ['<$50', '$50-100', '$100-200', '$200-500', '$500-1000', '>$1000']
train_txn['amt_bucket'] = pd.cut(train_txn['TransactionAmt'], bins=bins, labels=labels)
bucket_fraud = train_txn.groupby('amt_bucket', observed=True)['isFraud'].agg(['mean', 'count'])
for bucket, row in bucket_fraud.iterrows():
    print(f"    {bucket}: {row['mean']*100:.2f}% fraud ({int(row['count']):,} txns)")

# ── 10. ProductCD analysis ────────────────────────────────────────────────────
print("\n[10] ProductCD fraud rates:")
prod_fraud = train_txn.groupby('ProductCD')['isFraud'].agg(['mean', 'count'])
for prod, row in prod_fraud.iterrows():
    print(f"  {prod}: {row['mean']*100:.2f}% fraud  ({int(row['count']):,} txns)")

# ── 11. Key leakage risk: card1 as UID-aggregate feature ─────────────────────
print("\n[11] UID-aggregation features (leakage risk):")
print("  The model engineers UID features via forward feature selection (Parts 6-7).")
print("  These aggregate statistics across card1/addr1 combinations.")
print("  Checking card1 cardinality and fraud concentration:")
card1_stats = train_txn.groupby('card1')['isFraud'].agg(['mean', 'count'])
high_fraud_cards = (card1_stats['mean'] > 0.5).sum()
print(f"  Unique card1 values: {train_txn['card1'].nunique():,}")
print(f"  Card1 groups with >50% fraud rate: {high_fraud_cards}")
print(f"  ⚠️  If UID-aggregate features use test-set card statistics at inference,")
print(f"      this is a train-test contamination risk (depends on implementation).")

# ── 12. Summary ───────────────────────────────────────────────────────────────
print("\n" + "=" * 70)
print("SUMMARY OF QUANTITATIVE FINDINGS")
print("=" * 70)
print(f"""
🔴 CRITICAL:
   C1. No holdout ground truth — test set has no isFraud labels.
       All performance metrics are from CV on training data only.
       True generalization cannot be verified from submitted artifacts.

🟠 HIGH:
   H1. Class imbalance {int(fraud_counts[0]/fraud_counts[1])}:1 — requires stratified CV and proper scoring metric.
       AUC-ROC is reported but AUC-PR or log-loss would be more informative.
   H2. TransactionAmt highly skewed (skew={amt.skew():.1f}). Log transform is standard
       for XGBoost on monetary amounts — unclear if applied.

🟡 MEDIUM:
   M1. {high_miss} V-columns are >90% missing. Feature selection strategy critical.
   M2. UID-aggregate features (card1/addr1 aggregations) risk test-time leakage
       depending on how statistics are computed relative to the split.
   M3. Identity join rate {100*train_with_id/len(train_txn):.1f}% — missing for {100*(1-train_with_id/len(train_txn)):.1f}% of training data.
""")
print("Analysis complete.")
