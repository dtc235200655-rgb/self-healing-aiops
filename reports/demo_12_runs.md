# Kết quả 12 lượt Demo đầu-cuối qua VM1 Router (6 trường hợp × 2 lượt)

| Session | Kịch bản | Số mẫu CSV | Khớp nhãn pha (%) | Agent 1 | Tin cậy | Guardian | Action | Chế độ | Latency (s) |
|---|---|---:|---:|---|---:|---|---|---|---|
| DEMO12_VM1_NM_LOW_T1 | normal | 25 | 100.0% | - | - | None | - | - | - |
| DEMO12_VM1_NM_LOW_T2 | normal | 25 | 100.0% | - | - | None | - | - | - |
| DEMO12_VM1_NM_MED_T1 | normal | 25 | 100.0% | - | - | None | - | - | - |
| DEMO12_VM1_NM_MED_T2 | normal | 25 | 100.0% | - | - | None | - | - | - |
| DEMO12_VM1_ISP_LOW_T1 | isp | 25 | 93.8% | ISP_Degradation | 0.606 | True | collect_diagnostics | dry_run | 3.44 |
| DEMO12_VM1_ISP_LOW_T2 | isp | 25 | 100.0% | ISP_Degradation | 0.845 | False | - | dry_run | - |
| DEMO12_VM1_ISP_HIGH_T1 | isp | 25 | 100.0% | ISP_Degradation | 0.914 | True | collect_diagnostics | dry_run | 3.28 |
| DEMO12_VM1_ISP_HIGH_T2 | isp | 25 | 100.0% | ISP_Degradation | 0.945 | True | collect_diagnostics | dry_run | 3.16 |
| DEMO12_VM1_BF_LOW_T1 | brute | 25 | 37.5% | - | - | None | - | - | - |
| DEMO12_VM1_BF_LOW_T2 | brute | 25 | 37.5% | - | - | None | - | - | - |
| DEMO12_VM1_BF_HIGH_T1 | brute | 25 | 100.0% | BruteForce_Scan | 1.000 | True | collect_diagnostics | dry_run | 3.46 |
| DEMO12_VM1_BF_HIGH_T2 | brute | 25 | 100.0% | BruteForce_Scan | 1.000 | True | collect_diagnostics | dry_run | 3.36 |
