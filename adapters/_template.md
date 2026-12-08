# <tool>

**Repo.** `~/src/<tool>` — commit `<hash>` at time of writing.
**Hosts.** <thor-1, ada, cluster>
**Versions.** <TRT 10.7, CUDA 12.6, driver 580.xx, DRIVE OS 7.x> — a number from another version is
not comparable.

## Commands

Each entry: what it does, the exact line, what it writes.

### Smoke

The smallest invocation that still loads the config, the data and the device; under 5 minutes.

```bash
cd ~/src/<tool> && <literal command>
```

### Build

```bash
cd ~/src/<tool> && <literal command>
```

Writes: `<path/to/build.log>`, `<path/to/artifact.engine>`

### Benchmark

```bash
cd ~/src/<tool> && <literal command>
```

Writes: `<path/to/bench.log>`, `<path/to/times.json>`

### Train / fine-tune

```bash
cd ~/src/<tool> && <literal command>
```

Writes: `<checkpoint dir>`, `<metrics json/csv>`

### Export

```bash
cd ~/src/<tool> && <literal command>
```

Writes: `<path/to/model.onnx|engine>`

## Getting a number

`times.json` looks like:

```json
[{"computeMs": 17.8, "wallMs": 19.1, "batch": 1}]
```

Metric extraction for `metrics:` in an experiment spec:

```bash
python3 - <<'PY'
import json, statistics
rows = json.load(open("times.json"))
print(json.dumps({"latency_ms.p50": statistics.median(r["computeMs"] for r in rows)}))
PY
```

Units: <ms, images/s, mAP>. Which field the project's primary metric comes from: <field>.

## Invalid measurement

- <device busy / another process on the GPU>
- <clocks or power mode not at the baseline setting>
- <different TRT or driver version than the baseline run>
- <warmup skipped, or fewer than N iterations>

## Known quirks

- <e.g. first iteration always 3x slower; drop it>
- <e.g. needs `--no-tf32` on ada but not on thor>

## Last verified

<YYYY-MM-DD> on <host>, at commit `<hash>`, run `<absolute run path>`, kiseki `<tool>/<stamp>`.
