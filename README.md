# SupeRR Selector

Local cricket analytics dashboard backed by Cricsheet match JSON. The app provides batting and bowling rankings, all ten weighted factor scores, final Batting Pressure Reliability Score and Bowling Pressure Reliability Score values, player factor breakdowns, pressure analysis, and source/methodology notes.

## Run

Requires Python 3.10+ and no third-party packages.

```powershell
python server.py
```

Open `http://localhost:8000`. Keep the terminal open while using the site. The first run normalizes the bundled source archives and writes a local compressed cache; following starts load the cache. If data archives change size, the cache rebuilds.

## Data source

The ranking pipeline uses Cricsheet JSON archives and Cricsheet’s person/name register. Files are bundled under `data/cricsheet/` and are also available from [Cricsheet match downloads](https://cricsheet.org/matches/). The archive-level JSON schema documents delivery batter runs, total runs, extras, wickets, target, and overs at [Cricsheet JSON format](https://cricsheet.org/format/json/). Cricsheet’s data is licensed under Open Data Commons Attribution (ODC-By).

Downloaded 2026-11-17. Source archives bundled:

- IPL: 1,243 archive matches overall; 367 male matches from 2022–2026 used.
- T20 internationals: 5,849 archive matches overall; 2,469 male matches from 2022–2026 used.
- Big Bash League: 662 archive matches overall; 221 from 2022 onward used.
- SA20: 130 archive matches; all 130 from 2023 onward used.
- Syed Mushtaq Ali Trophy: 695 archive matches overall; 91 from 2022 onward used.

The archive is maintained open data rather than the official IPL score feed. Cricsheet reports that some matches are withheld, including matches involving Afghanistan. All counts represent the bundled archive snapshot, not a claim of complete official records. The original supplied CSVs are retained in `data/original_pack/` for reference and are **not** used in rankings.

## Coverage and classification

Only male T20 records are included, filtered by match date from 2022 onward (SA20 from its first season in 2023). The app ranks IPL, senior T20I, BBL, SA20, and SMAT separately. Additional T20, U-19, and Team A dashboards are excluded from the navigation because source data and, where needed, eligibility metadata are unavailable.

## Scoring formulas

The batting and bowling reliability-score labels and weights follow the project brief; there is no universal ICC/MCC standard for these project scores. These are documented project formulas:

- Each factor is converted to a midrank percentile from 0–100 within its competition ranking pool. Higher is better except dot-ball percentage, pressure economy, bowling average, and death-over economy.
- Final score = the weighted mean of available factor percentiles. N/A factors are omitted and available weights renormalized to 100% for that player.
- Sample adjustment = `min(1, sqrt(pressure_matches / 5))`. Final reliability score = available-factor weighted mean × sample adjustment.
- Ranking tables and player profiles display actual raw factor values (with N/A where source data is unavailable). Final scores still convert each raw factor to a competition-relative percentile internally before applying the weights, because the factors use different units. The detailed formulas and weights appear in the app.

### Batting factors and raw metrics

| Factor | Weight | Raw metric |
|---|---:|---|
| Pressure strike rate | 16% | Pressure batter runs ÷ pressure balls faced × 100 |
| Pressure batting average | 12% | Pressure batter runs ÷ pressure dismissals |
| Boundary percentage | 8% | Actual batter boundary balls ÷ batter balls faced × 100 |
| Dot-ball percentage | 8% | Pressure legal balls with zero total runs ÷ pressure legal balls × 100 |
| Pressure runs contribution | 8% | Player pressure runs ÷ team pressure runs in sampled matches × 100 |
| Chase performance | 12% | Pressure second-innings batter runs ÷ balls faced × 100 |
| Consistency | 10% | `1 ÷ (1 + CV)` of match pressure strike rates |
| Performance retention | 10% | Pressure strike rate ÷ normal strike rate × 100 |
| Away-ground performance | 8% | N/A; source does not classify home/away/neutral |
| Unfavourable-pitch adaptability | 8% | N/A; source has no structured pitch reports |

### Bowling factors and raw metrics

| Factor | Weight | Raw metric |
|---|---:|---|
| Pressure economy rate | 16% | Bowler-conceded pressure runs ÷ pressure legal balls × 6 |
| Pressure wicket rate | 16% | Bowler-credited pressure wickets ÷ pressure legal balls × 6 |
| Dot-ball percentage | 12% | Pressure legal balls with zero total runs ÷ pressure legal balls × 100 |
| Boundary prevention | 8% | `(1 − pressure boundary balls ÷ pressure legal balls) × 100` |
| Bowling average | 8% | Bowler-conceded pressure runs ÷ pressure wickets |
| Death-over performance | 8% | Pressure overs 16–20 bowler-conceded runs ÷ legal balls × 6 |
| Consistency | 8% | `1 ÷ (1 + CV)` of match pressure economy rates |
| Performance retention | 6% | Normal economy ÷ pressure economy × 100 |
| Away-ground performance | 8% | N/A; source does not classify home/away/neutral |
| Unfavourable-pitch adaptability | 10% | N/A; source has no structured pitch reports |

### Delivery accounting

- Batter runs, total delivery runs, and extra types come from separate Cricsheet fields.
- Bowling legal balls exclude wides and no-balls. Batter balls faced exclude wides and include no-balls.
- Bowler-conceded runs = batter runs + wide runs + no-ball extras; byes, leg-byes, and penalty runs are excluded, following MCC Law 18.10.3.
- Batter outs include run outs and other dismissals except retired hurt. Bowler wickets exclude run out, retired hurt/out, obstructing the field, and timed out.
- A boundary factor counts only batter 4s/6s not marked `non_boundary` by Cricsheet.
- DLS/revised chase targets and innings overs are read from Cricsheet innings `target` metadata when present. Overs notation such as `19.3` is converted to 117 balls, not 19.3 decimal overs.
- Super overs are excluded from standard innings rankings.

### Pressure index (DMPI)

Pressure is estimated before each delivery. In a chase, `P = 100 × (0.35R + 0.25W + 0.25B + 0.15C)`, where `R = clamp((required rate − 6) / 12, 0, 1)`, `W = wickets lost / 10`, `B = 1 − balls remaining / innings limit`, and `C = 1 − clamp(|required rate − current rate| / 12, 0, 1)`. In the first innings, where no chase rate exists, `P = 100 × (0.70B + 0.30W)`. High pressure begins at 50. This DMPI is a transparent project heuristic, not an official cricket formula; it needs calibration against expert-labeled match states.

## Source and methodology links

- [Cricsheet match data and downloads](https://cricsheet.org/matches/)
- [Cricsheet JSON schema](https://cricsheet.org/format/json/)
- [Cricsheet people register](https://cricsheet.org/register/)
- [MCC Laws of Cricket, 2026 edition](https://www.lords.org/getattachment/d9eb43d5-5935-4634-b170-da698e0e9d6e/Laws-of-Cricket-2017-Code-4th-Edition-%282026%29.pdf)
