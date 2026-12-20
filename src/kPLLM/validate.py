"""Validate data/corpus.jsonl with kpw: every model must parse (templates are expanded first) and survive one simulation step.

Usage: python validate.py [--kpw path/to/kpw.dll] [--workers 4] [--timeout 60]
Output: data/validated.jsonl and data/rejected.jsonl (with status and kpw's message).
Build kpw first: dotnet build src/kpw/kpw.csproj
"""
import argparse
import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
REPO = HERE.parents[1]
DATA = HERE / "data"
DEFAULT_KPW = HERE.parent / "kpw" / "bin" / "Debug" / "net8.0" / "kpw.dll"
PARSE_MARKERS = ("Parsing failed", "Cannot run the indexation")
INCLUDE_RE = re.compile(r'^\s*#include\s+"([^"]+)"', re.M)
ERROR_LINE_RE = re.compile(r"Exception|[Ee]xpected|Parsing failed")


def summarize(output):
    # kpw logs every indexed line, so the actual error is rarely at the start.
    errors = [re.sub(r"Source: \S+", "", l.strip()) for l in output.splitlines() if ERROR_LINE_RE.search(l)]
    return " | ".join(errors[:2])[:600] if errors else output[-300:]


def copy_includes(rec, tmp):
    origin = REPO / rec["source"].split("!")[0].split("@")[0]
    for name in INCLUDE_RE.findall(rec["code"]):
        sibling = origin.parent / name
        if sibling.is_file():
            shutil.copy(sibling, Path(tmp) / name)


def simulate(rec, kpw, timeout, steps=1, seed=0):
    """Run kpw on a record; the result also carries kpw's configurations-only output."""
    # kpw expands templates itself, but writes the expansion to the temp dir, so give it a private one.
    with tempfile.TemporaryDirectory(prefix="kpw_val_") as tmp:
        model = Path(tmp) / f"{rec['id']}.{rec['dialect']}"
        model.write_text(rec["code"] + "\n", encoding="utf-8")
        copy_includes(rec, tmp)
        try:
            proc = subprocess.run(["dotnet", str(kpw), "-s", str(model), f"Steps={steps}", f"Seed={seed}",
                                   "ConfigurationsOnly=true"],
                                  capture_output=True, text=True, timeout=timeout,
                                  env={**os.environ, "TMPDIR": tmp}, cwd=tmp)
        except subprocess.TimeoutExpired:
            return {"status": "timeout", "message": f"no result after {timeout}s", "output": ""}
    output = (proc.stdout + proc.stderr).strip()
    if any(m in output for m in PARSE_MARKERS):
        return {"status": "parse_error", "message": summarize(output), "output": output}
    if proc.returncode != 0:
        return {"status": "runtime_error", "message": summarize(output) or f"exit code {proc.returncode}", "output": output}
    return {"status": "ok", "message": "", "output": output}


def validate(rec, kpw, timeout):
    res = simulate(rec, kpw, timeout)
    res.pop("output")
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kpw", type=Path, default=DEFAULT_KPW)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--timeout", type=int, default=60)
    ap.add_argument("--input", type=Path, default=DATA / "corpus.jsonl")
    args = ap.parse_args()
    if not args.kpw.exists():
        raise SystemExit(f"{args.kpw} not found; build it with: dotnet build src/kpw/kpw.csproj")

    records = [json.loads(l) for l in args.input.read_text(encoding="utf-8").splitlines() if l]
    with concurrent.futures.ThreadPoolExecutor(args.workers) as pool:
        results = list(pool.map(lambda r: validate(r, args.kpw, args.timeout), records))

    counts = {}
    with (DATA / "validated.jsonl").open("w", encoding="utf-8") as ok, \
            (DATA / "rejected.jsonl").open("w", encoding="utf-8") as bad:
        for rec, res in zip(records, results):
            counts[res["status"]] = counts.get(res["status"], 0) + 1
            if res["status"] == "ok":
                ok.write(json.dumps(rec, ensure_ascii=False) + "\n")
            else:
                bad.write(json.dumps({**rec, **res}, ensure_ascii=False) + "\n")
    print(f"{len(records)} models: {counts}")
    for rec, res in zip(records, results):
        if res["status"] != "ok":
            print(f"  {res['status']}: {rec['source']}: {res['message'][:200]}")


if __name__ == "__main__":
    main()
