# Track B Experimental Results Summary

Generated with `research_benchmarks.py` | PPO v2 loaded: `True` | PPO v3 loaded: `True` | Seeds: `[11, 22, 33, 44, 55]` | Steps: `180`

## 1. Multi-Seed Corridor Policy Benchmark (Mean ± Std across 5 seeds)

| Scenario | Policy | GC | Avg Wait (s) | p95 Wait (s) | Jain's Fairness | Ambulance Trip (s) | MMU Faults |
|---|---|---:|---:|---:|---:|---:|---:|
| low | `fixed_time` | No | 5.23 ± 0.33 | 19.8 ± 0.45 | 0.9900 ± 0.0100 | 150.5 ± 0.34 | 0 |
| low | `actuated` | No | 3.3 ± 0.13 | 13.0 ± 0.0 | 0.9900 ± 0.0100 | 100.8 ± 0.87 | 0 |
| low | `max_pressure` | No | 3.38 ± 0.12 | 13.0 ± 0.0 | 0.9900 ± 0.0100 | 101.96 ± 1.05 | 0 |
| low | `density_fair` | No | 12.3 ± 0.74 | 34.8 ± 1.64 | 1.0000 ± 0.0000 | 145.07 ± 14.48 | 0 |
| low | `ppo` | No | 3.72 ± 0.24 | 14.4 ± 0.55 | 0.9800 ± 0.0100 | 105.8 ± 14.91 | 0 |
| low | `ppo_v3` | No | 5.16 ± 0.37 | 21.8 ± 2.86 | 0.8500 ± 0.0500 | 101.28 ± 15.05 | 0 |
| low | `density_fair` | Yes | 12.15 ± 0.7 | 35.2 ± 1.48 | 0.9900 ± 0.0100 | 71.4 ± 0.0 | 0 |
| low | `max_pressure` | Yes | 4.15 ± 0.22 | 15.2 ± 0.84 | 0.9400 ± 0.0200 | 71.4 ± 0.0 | 0 |
| low | `ppo_v3` | Yes | 6.14 ± 0.53 | 26.8 ± 3.9 | 0.8100 ± 0.0800 | 71.4 ± 0.0 | 0 |
| rush_hour | `fixed_time` | No | 6.79 ± 0.12 | 22.0 ± 0.0 | 0.9900 ± 0.0100 | 151.2 ± 0.39 | 0 |
| rush_hour | `actuated` | No | 5.39 ± 0.12 | 16.4 ± 0.55 | 1.0000 ± 0.0000 | 115.06 ± 9.99 | 0 |
| rush_hour | `max_pressure` | No | 5.26 ± 0.09 | 15.2 ± 0.45 | 1.0000 ± 0.0000 | 103.94 ± 14.36 | 0 |
| rush_hour | `density_fair` | No | 24.69 ± 0.72 | 66.8 ± 1.79 | 0.9900 ± 0.0000 | None ± None | 0 |
| rush_hour | `ppo` | No | 5.2 ± 0.16 | 15.2 ± 0.45 | 1.0000 ± 0.0000 | 127.22 ± 1.98 | 0 |
| rush_hour | `ppo_v3` | No | 7.07 ± 0.34 | 25.8 ± 2.39 | 0.9200 ± 0.0500 | 101.44 ± 19.43 | 0 |
| rush_hour | `density_fair` | Yes | 21.64 ± 1.11 | 61.0 ± 3.67 | 0.9900 ± 0.0000 | 77.94 ± 4.05 | 0 |
| rush_hour | `max_pressure` | Yes | 6.74 ± 0.18 | 22.6 ± 1.14 | 0.9500 ± 0.0200 | 71.76 ± 0.57 | 0 |
| rush_hour | `ppo_v3` | Yes | 8.92 ± 0.66 | 34.0 ± 3.74 | 0.8100 ± 0.0400 | 71.4 ± 0.0 | 0 |
| incident_blockage | `fixed_time` | No | 6.54 ± 0.16 | 21.6 ± 0.55 | 0.9900 ± 0.0100 | 151.18 ± 0.23 | 0 |
| incident_blockage | `actuated` | No | 5.17 ± 0.13 | 15.8 ± 0.45 | 1.0000 ± 0.0000 | 118.44 ± 23.27 | 0 |
| incident_blockage | `max_pressure` | No | 5.06 ± 0.18 | 15.2 ± 0.45 | 1.0000 ± 0.0000 | 94.8 ± 12.06 | 0 |
| incident_blockage | `density_fair` | No | 22.38 ± 0.94 | 60.6 ± 2.3 | 1.0000 ± 0.0000 | None ± None | 0 |
| incident_blockage | `ppo` | No | 5.01 ± 0.07 | 15.0 ± 0.0 | 1.0000 ± 0.0000 | 116.0 ± 11.85 | 0 |
| incident_blockage | `ppo_v3` | No | 7.04 ± 0.09 | 26.2 ± 1.3 | 0.9400 ± 0.0300 | 101.2 ± 18.89 | 0 |
| incident_blockage | `density_fair` | Yes | 20.37 ± 0.55 | 58.4 ± 2.3 | 0.9900 ± 0.0000 | 74.38 ± 2.04 | 0 |
| incident_blockage | `max_pressure` | Yes | 6.63 ± 0.18 | 22.6 ± 1.34 | 0.9500 ± 0.0200 | 71.4 ± 0.0 | 0 |
| incident_blockage | `ppo_v3` | Yes | 8.73 ± 0.75 | 33.0 ± 2.74 | 0.8600 ± 0.0400 | 71.4 ± 0.0 | 0 |
| multi_ambulance | `fixed_time` | No | 6.56 ± 0.17 | 21.6 ± 0.55 | 0.9900 ± 0.0100 | 151.24 ± 0.23 | 0 |
| multi_ambulance | `actuated` | No | 5.1 ± 0.14 | 15.4 ± 0.55 | 1.0000 ± 0.0000 | 112.86 ± 4.95 | 0 |
| multi_ambulance | `max_pressure` | No | 4.96 ± 0.1 | 15.0 ± 0.0 | 1.0000 ± 0.0000 | 99.64 ± 10.34 | 0 |
| multi_ambulance | `density_fair` | No | 21.79 ± 0.91 | 57.8 ± 3.03 | 1.0000 ± 0.0000 | 117.4 ± 0.0 | 0 |
| multi_ambulance | `ppo` | No | 4.91 ± 0.1 | 15.0 ± 0.0 | 1.0000 ± 0.0000 | 112.52 ± 11.8 | 0 |
| multi_ambulance | `ppo_v3` | No | 6.93 ± 0.29 | 25.6 ± 1.14 | 0.9500 ± 0.0400 | 88.92 ± 11.57 | 0 |
| multi_ambulance | `density_fair` | Yes | 18.79 ± 0.55 | 55.0 ± 2.12 | 0.9900 ± 0.0100 | 73.26 ± 1.77 | 0 |
| multi_ambulance | `max_pressure` | Yes | 7.89 ± 0.12 | 29.6 ± 1.34 | 0.9200 ± 0.0100 | 71.4 ± 0.0 | 0 |
| multi_ambulance | `ppo_v3` | Yes | 11.11 ± 0.59 | 46.6 ± 3.21 | 0.7700 ± 0.0200 | 71.4 ± 0.0 | 0 |

## 2. Safety-Stack Ablation Study (`incident_blockage`, 5 seeds)

| Variant | Avg Wait (s) | Max Wait (s) | Jain's Fairness | Unsafe Direct Switches | Spillback Holds | Downstream Overflow Ticks | MMU Faults |
|---|---:|---:|---:|---:|---:|---:|---:|
| Full Safety Stack | 20.37 ± 0.55 | 97.8 ± 6.22 | 0.9900 | 0 | 21 | 13 | 0 |
| No Post-Corridor Recovery | 20.6 ± 0.65 | 97.8 ± 6.22 | 0.9900 | 0 | 21 | 13 | 0 |
| No Spillback Gating | 20.01 ± 0.45 | 97.8 ± 6.22 | 0.9900 | 0 | 0 | 20 | 0 |
| No Clearance Interlock (Unsafe) | 8.93 ± 0.82 | 70.8 ± 10.28 | 0.9900 | 450 | 11 | 17 | 0 |

## 3. Perception Uncertainty & Camera Dropout Stress Test (`rush_hour`, 5 seeds)

| Dropout | Count Noise (%) | Avg Queue | Avg Wait (s) | Ambulance Trip (s) | Failsafe Latency (ticks) | MMU Faults |
|---|---:|---:|---:|---:|---:|---:|
| No Dropout | 0.0 | 11.98 ± 0.91 | 21.64 ± 1.11 | 77.94 ± 4.05 | 0 | 0 |
| No Dropout | 10.0 | 11.92 ± 0.91 | 21.61 ± 0.83 | 76.76 ± 3.36 | 0 | 0 |
| No Dropout | 25.0 | 11.88 ± 0.97 | 21.88 ± 0.95 | 75.8 ± 3.07 | 0 | 0 |
| No Dropout | 50.0 | 12.95 ± 0.76 | 20.71 ± 0.92 | 78.98 ± 4.84 | 0 | 0 |
| J1 Dropout 15s (t=60..75) | 0.0 | 12.95 ± 0.91 | 21.35 ± 0.72 | 77.94 ± 4.05 | 0 | 0 |
| J1 Dropout 15s (t=60..75) | 10.0 | 12.86 ± 0.9 | 21.4 ± 0.74 | 76.76 ± 3.36 | 0 | 0 |
| J1 Dropout 15s (t=60..75) | 25.0 | 12.8 ± 0.94 | 21.44 ± 1.0 | 75.8 ± 3.07 | 0 | 0 |
| J1 Dropout 15s (t=60..75) | 50.0 | 13.76 ± 0.54 | 20.45 ± 1.13 | 78.98 ± 4.84 | 0 | 0 |

## 4. Enforcement Clock-Skew & Yellow-Preservation False-Citation Study (n=2000 crossings)

| NTP Skew (±ms) | Naive False Citation (%) | Yellow-Aware False Citation (%) | Skew-Aware False Citation (%) | Skew-Aware Abstained (%) |
|---:|---:|---:|---:|---:|
| ±0 | 38.12 | 0.0 | 0.0 | 0.05 |
| ±100 | 37.17 | 0.29 | 0.0 | 4.35 |
| ±250 | 38.92 | 0.91 | 0.0 | 11.05 |
| ±500 | 40.27 | 1.65 | 0.0 | 21.95 |
| ±1000 | 40.74 | 3.98 | 0.0 | 47.65 |

## 5. Cryptographic Audit-Chain Tamper Detection & Scalability

- **Single-field tamper detection:** **120/120 (100.0%)**

| Chain Entries | Append Total (ms) | Append / Entry (µs) | Full Verify (ms) | Valid |
|---:|---:|---:|---:|---|
| 100 | 1.81 | 18.1 | 1.87 | True |
| 1000 | 19.52 | 19.5 | 19.52 | True |
| 5000 | 103.08 | 20.6 | 98.66 | True |

| Junctions | Avg Tick Time (ms) | Per Junction (µs) |
|---:|---:|---:|
| 4 | 0.151 | 37.7 |
| 8 | 0.307 | 38.4 |
| 16 | 0.665 | 41.6 |
| 32 | 1.251 | 39.1 |
