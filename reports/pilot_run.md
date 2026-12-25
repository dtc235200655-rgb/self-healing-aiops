# Pilot model run

## Inputs

- 12 scenario-bench CSV sessions from the BF, BW, ISP, and NM archives.
- Manually collected `BW_011_merged.csv` and `BW_012_merged.csv`.
- Total: 2,459 rows across 14 sessions.
- Class counts: Normal 1,035; Bandwidth_Hog 578; ISP_Degradation 423; BruteForce_Scan 423.
- Feature set: 15 numeric telemetry features. `scenario`, timestamp, session ID, and label are not model features.

## Evaluation

A 3-fold `StratifiedGroupKFold` keeps each entire session in one fold. Out-of-fold accuracy is 94.8%; macro-F1 is 0.958.

Per-class F1: Bandwidth_Hog 0.903; BruteForce_Scan 1.000; ISP_Degradation 0.993; Normal 0.936. The confusion matrix shows 108 Normal rows predicted as Bandwidth_Hog, so the pilot tends to over-alert on bandwidth. Keep this limitation in the presentation.

## Limits

- Three distinct BF, ISP, and scenario-bench BW sessions are available; this is a pilot, not a four-session-per-label collection gate.
- BW_011 and BW_012 add two measured Bandwidth_Hog sessions. BW_012 contributes 47 aligned merged rows because its probe began late.
- `failed_login_10s` is missing for BW_011/BW_012 rows, and `probe_rtt_ms` is missing in three ISP_001 rows. LightGBM handles these feature values as missing.
- No CIC-IDS2017 or UNSW-NB15 files are part of this run.
- Metrics are grouped cross-validation within this lab dataset, not an external benchmark or an independent deployment test.

## Reproduce and demo

From the project root:

```powershell
.\.venv\Scripts\python.exe tools\train_pilot.py
```

After the local Ollama service is running:

```powershell
.\.venv\Scripts\python.exe -m self_healing_aiops.cli run --input samples\pilot_input.json --model models\anomaly_model_pilot.joblib --policy configs\policy.yaml --audit data\pilot_audit.jsonl --ollama-model qwen2.5:3b-instruct
```

The model prediction and SHAP inference path were smoke-checked on `samples/pilot_input.json`; the full LangGraph/LLM workflow was not run because Ollama was not listening on localhost:11434 at the time of the check.
