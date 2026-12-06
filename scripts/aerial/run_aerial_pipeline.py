"""One command: fetch default datasets -> build manifests -> train -> evaluate against the release bar.

    .\\.venv\\Scripts\\python.exe scripts\\aerial\\run_aerial_pipeline.py

Unattended and resumable: re-running skips finished downloads and stages (training resumes from
last.pth). Progress goes to models/vision/aerial/<version>/pipeline_log.txt (flushed per line); the
last line is "PIPELINE_DONE releasable=<true|false>" or "PIPELINE_FAILED <reason>".
Only commercially usable datasets with a direct HTTPS download are used (see docs/ml/aerial_model.md).
Existing models, checkpoints and datasets are never deleted or overwritten.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import MODELS, PROC, ROOT, add_log_file, log, now, write_json  # noqa: E402


def run_stage(name: str, script: str, args: list[str]) -> int:
    log(f"=== stage {name}: {script} {' '.join(args)}")
    env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
    process = subprocess.Popen([sys.executable, "-u", str(HERE / script), *args], cwd=str(ROOT), env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    for line in process.stdout:
        line = line.rstrip()
        if line:
            log(f"  [{name}] {line[26:] if line[:4].isdigit() and 'T' in line[:20] else line}")
    code = process.wait()
    log(f"=== stage {name} exit code {code}")
    return code


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--detects", default="weed", choices=["weed", "crop_stress", "disease_symptom"])
    parser.add_argument("--version", default="v1")
    parser.add_argument("--epochs", type=int, default=60)
    parser.add_argument("--max-minutes", type=float, default=150.0, help="training time budget")
    parser.add_argument("--batch", type=int, default=8)
    parser.add_argument("--workers", type=int, default=0 if os.name == "nt" else 2)
    parser.add_argument("--crop", type=int, default=512)
    parser.add_argument("--samples-per-epoch", type=int, default=800)
    parser.add_argument("--device", default="auto")
    parser.add_argument("--no-pretrained", action="store_true")
    parser.add_argument("--skip-fetch", action="store_true")
    parser.add_argument("--raw-dir", type=Path, help="(tests) downloaded datasets folder")
    parser.add_argument("--own-dir", type=Path, help="your own labelled footage (default datasets/aerial_own)")
    parser.add_argument("--data-dir", type=Path, help="(tests) processed data folder")
    parser.add_argument("--out-dir", type=Path, help="(tests) model folder")
    args = parser.parse_args(argv)

    out = args.out_dir or MODELS / args.version
    out.mkdir(parents=True, exist_ok=True)
    add_log_file(out / "pipeline_log.txt")
    state_file = out / "pipeline_state.json"
    state = json.loads(state_file.read_text(encoding="utf-8")) if state_file.is_file() else {"stages": {}}

    def mark(stage: str, status: str) -> None:
        state["stages"][stage] = {"status": status, "at": now()}
        write_json(state_file, state)

    def fail(reason: str) -> int:
        mark("pipeline", "failed")
        log(f"PIPELINE_FAILED {reason}")
        return 1

    log(f"pipeline start: detects={args.detects} version={args.version} python {platform.python_version()} on {platform.system()} {platform.release()}")
    try:
        import torch
        cuda = torch.cuda.is_available()
        log(f"torch {torch.__version__}; CUDA available: {cuda}" + (f"; GPU {torch.cuda.get_device_name(0)}" if cuda else " (training will run on CPU and be slow)"))
    except Exception as exc:
        return fail(f"torch import failed: {type(exc).__name__}: {exc}")
    free_gb = shutil.disk_usage(ROOT).free / 1e9
    log(f"repository {ROOT} ({len(str(ROOT))} chars); free disk {free_gb:.1f} GB")
    if free_gb < 6:
        return fail(f"less than 6 GB free disk space ({free_gb:.1f} GB)")

    evaluation_file = out / "evaluation.json"
    if evaluation_file.is_file() and json.loads(evaluation_file.read_text(encoding="utf-8")).get("status") == "evaluated":
        releasable = json.loads(evaluation_file.read_text(encoding="utf-8")).get("releasable")
        log(f"{out.name} is already evaluated; nothing to do (use --version v2 for a new run)")
        log(f"PIPELINE_DONE releasable={str(bool(releasable)).lower()}")
        return 0

    if not args.skip_fetch:
        code = run_stage("fetch", "fetch_aerial_datasets.py", [])
        mark("fetch", "ok" if code == 0 else f"partial (exit {code})")
        if code != 0:
            log("some downloads failed; continuing with what is available (re-run later to resume)")
    data = args.data_dir or PROC / args.detects
    build_args = ["--detects", args.detects, "--out", str(data)]
    if args.raw_dir:
        build_args += ["--raw", str(args.raw_dir)]
    if args.own_dir:
        build_args += ["--own", str(args.own_dir)]
    code = run_stage("build", "build_aerial_manifests.py", build_args)
    if code != 0:
        mark("build", f"failed (exit {code})")
        return fail(f"manifest build failed (exit {code}); see log above")
    mark("build", "ok")
    if not (out / "train_done.json").is_file():
        code = run_stage("train", "train_aerial.py", ["--detects", args.detects, "--data", str(data), "--out", str(out),
                                                       "--epochs", str(args.epochs), "--max-minutes", str(args.max_minutes),
                                                       "--batch", str(args.batch), "--workers", str(args.workers),
                                                       "--crop", str(args.crop), "--samples-per-epoch", str(args.samples_per_epoch),
                                                       "--device", args.device] + (["--no-pretrained"] if args.no_pretrained else []))
        if code != 0:
            mark("train", f"failed (exit {code})")
            return fail(f"training failed (exit {code}); re-run to resume from last.pth")
    mark("train", "ok")
    code = run_stage("evaluate", "evaluate_aerial.py", ["--out", str(out), "--data", str(data), "--device", args.device])
    if code != 0:
        mark("evaluate", f"failed (exit {code})")
        return fail(f"evaluation failed (exit {code})")
    mark("evaluate", "ok")
    evaluation = json.loads(evaluation_file.read_text(encoding="utf-8"))
    mark("pipeline", "done")
    if not evaluation.get("releasable"):
        log(f"not releasable: {evaluation.get('not_releasable_reason')}")
    log(f"PIPELINE_DONE releasable={str(bool(evaluation.get('releasable'))).lower()}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        log("PIPELINE_FAILED interrupted by user (re-run to resume)")
        sys.exit(130)
    except Exception as exc:  # last-resort: always leave a final status line
        log(f"PIPELINE_FAILED {type(exc).__name__}: {exc}")
        sys.exit(1)
