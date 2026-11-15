# Findings

Append only, newest last. Every entry is labelled and carries a run id. A statement without a run
id is a hypothesis, not a finding.

Labels: `FACT` (measured), `OBSERVATION` (pattern, unexplained), `INTERPRETATION` (what it means,
plus the alternative you cannot rule out), `HYPOTHESIS` (a prediction).

---

## 2026-11-16 — EXP-001 — baseline

**FACT** `latency_ms.p50 = 21.3` on thor-1, fp16, TRT 10.x, commit `abc1234`
(run `runs/2026-11-16T02-10-EXP-001-a01`, kiseki `trt-bench/20261116T021000`).

**INTERPRETATION** This is the reference number for every variant on thor-1. It cannot be compared
to the ada numbers in EXP-014: different device, different TRT build.

**HYPOTHESIS** int4 AWQ should cut it to ≤ 18 ms; if it does not, the bottleneck is memory-bound
pre/post-processing rather than weights.
