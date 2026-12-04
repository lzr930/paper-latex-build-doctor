"""Package-level reproducibility check for the LaTeX build-doctor skill.

    python src/reproduce.py            # exit 0 when every row passes

It answers one question: can a stranger, on a clean machine, get the same
bytes we shipped? It rebuilds the worked example twice from the committed
inputs (requires a TeX engine on PATH), replays the audit and self-check,
and verifies the committed example matches byte-for-byte. Project sources
ship as .tex.txt/.bib.txt because the platform resource whitelist only
accepts text extensions; the comparison maps the names, and PDFs stay a
runtime-only artefact.

Rows, in the order they matter:

1. **budget** — file count, per-file size, total size, no symlinks, valid UTF-8.
2. **syntax** — every .py compiles.
3. **deterministic** — two engine runs, byte-identical outputs.
4. **matches the example** — the fresh run equals examples/demo-case/output.
5. **selfcheck** — audit replay and all tamper negatives pass (engine-free).
6. **baseline** — the naive stop-at-first-error comparison runs (engine-free).
7. **engineless** — with --no-engine the pipeline still produces honest
   partial results (documents the missing-engine failure mode).

When no TeX engine is installed, rows 3 and 4 report SKIP and are excluded
from the totals; everything else still verifies offline.
"""

import argparse
import os
import py_compile
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import matlib  # noqa: E402
import texlib  # noqa: E402

SKIP_DIRS = {".git", ".t", ".scratch", "__pycache__", ".baseline", "work"}
LIMITS = {"files": 50, "file_bytes": 500 * 1024, "total_bytes": 2 * 1024 * 1024}
# runtime-only artefacts never committed to the bundle
RUNTIME_ONLY_SUFFIXES = (".pdf", ".xdv", ".synctex.gz", ".aux", ".log", ".bbl")
# bundle names carry .txt; fresh runtime names map onto them
TXT_SUFFIX_EXTS = (".tex", ".bib", ".sty", ".cls")


def row(out, name, ok, detail="", skipped=False):
    out.append({"name": name, "ok": bool(ok), "detail": detail,
                "skipped": bool(skipped)})
    print("%s %-32s %s" % ("SKIP" if skipped else ("PASS" if ok else "FAIL"),
                           name, detail))
    return ok


def inventory(out, root):
    files = []
    for base, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in names:
            files.append(os.path.join(base, name))
    rel = [os.path.relpath(path, root).replace("\\", "/") for path in files]
    outputs = [name for name in rel if name.startswith("examples/demo-case/output/")]
    resources = [name for name in rel if name not in outputs]

    too_big = [name for name in rel
               if os.path.getsize(os.path.join(root, name)) > LIMITS["file_bytes"]]
    total = sum(os.path.getsize(os.path.join(root, name)) for name in resources)
    links = [name for name in rel if os.path.islink(os.path.join(root, name))]

    broken = []
    for name in rel:
        try:
            matlib.read_text(os.path.join(root, name))
        except (UnicodeDecodeError, ValueError):
            broken.append(name)

    row(out, "budget: resource files", len(resources) <= LIMITS["files"],
        "%d resources + %d example outputs (cap %d on resources)"
        % (len(resources), len(outputs), LIMITS["files"]))
    row(out, "budget: total size", total <= LIMITS["total_bytes"],
        "%.0f KB of %.0f KB" % (total / 1024.0, LIMITS["total_bytes"] / 1024.0))
    row(out, "budget: largest file", not too_big,
        "%.0f KB max" % (max(os.path.getsize(os.path.join(root, name)) for name in rel) / 1024.0)
        if not too_big else ", ".join(too_big))
    row(out, "budget: no symlinks", not links, "%d symlinks" % len(links))
    row(out, "budget: utf-8 readable", not broken,
        "%d text files read" % len(rel) if not broken else ", ".join(broken[:3]))
    return rel


def syntax(out, root):
    targets = []
    for folder in ("scripts", "src"):
        base = os.path.join(root, folder)
        if not os.path.isdir(base):
            continue
        for name in sorted(os.listdir(base)):
            if name.endswith(".py"):
                targets.append(os.path.join(base, name))
    failures = []
    for path in targets:
        try:
            py_compile.compile(path, doraise=True,
                               cfile=os.path.join(tempfile.gettempdir(), "x.pyc"))
        except py_compile.PyCompileError as error:
            failures.append("%s: %s" % (os.path.basename(path),
                                        str(error).splitlines()[-1]))
    row(out, "syntax: python compiles", not failures,
        "%d modules" % len(targets) if not failures else "; ".join(failures[:3]))


def build(root, out_dir, work_dir, built_at, extra=None):
    command = [sys.executable, os.path.join(root, "scripts", "run_all.py"),
               "--input", os.path.join(root, "examples", "demo-case", "input"),
               "--work", work_dir, "--out", out_dir, "--built-at", built_at]
    if extra:
        command.extend(extra)
    return subprocess.run(command, cwd=root, capture_output=True, text=True)


def digests(folder):
    table = {}
    for base, dirs, names in os.walk(folder):
        for name in sorted(names):
            path = os.path.join(base, name)
            rel = os.path.relpath(path, folder).replace("\\", "/")
            table[rel] = matlib.sha256_file(path)
    return table


def committed_map(root):
    folder = os.path.join(root, "examples", "demo-case", "output")
    if not os.path.isdir(folder) or not os.listdir(folder):
        return None
    return digests(folder)


def match_key(rel, committed):
    """Fresh runtime name -> committed bundle name (runtime sources carry a
    .txt suffix in the bundle; PDFs are runtime-only)."""
    if rel.lower().endswith(RUNTIME_ONLY_SUFFIXES):
        return None
    if rel in committed:
        return rel
    if rel == "SHA256SUMS" and "SHA256SUMS.txt" in committed:
        return "SHA256SUMS.txt"
    stem, ext = os.path.splitext(rel)
    if ext.lower() in TXT_SUFFIX_EXTS and rel + ".txt" in committed:
        return rel + ".txt"
    return rel  # unmapped; will surface as an extra


def fresh_dir(work_root, base):
    """First unused dir name: base, base-2, base-3... (no bulk deletes)."""
    candidate = os.path.join(work_root, base)
    n = 2
    while os.path.isdir(candidate):
        candidate = os.path.join(work_root, "%s-%d" % (base, n))
        n += 1
    matlib.ensure_dir(candidate)
    return candidate


def deterministic(out, root, work_root, built_at):
    first = fresh_dir(work_root, "run-a")
    second = fresh_dir(work_root, "run-b")
    done = build(root, first, os.path.join(work_root, "work-a"), built_at)
    if done.returncode != 0:
        row(out, "deterministic: two runs", False,
            "first run exited %d: %s" % (done.returncode, done.stderr[-200:]))
        return None
    build(root, second, os.path.join(work_root, "work-b"), built_at)
    a, b = digests(first), digests(second)
    differing = [name for name in a if a.get(name) != b.get(name)]
    ok = set(a) == set(b) and not differing
    row(out, "deterministic: two runs", ok,
        "%d files identical" % len(a) if ok else "differs: %s" % ", ".join(differing[:4]))
    return first


def matches_example(out, root, fresh):
    committed = committed_map(root)
    if not committed:
        row(out, "example: committed output", False,
            "examples/demo-case/output is empty")
        return
    a, b = {}, {}
    for rel, digest in digests(fresh).items():
        key = match_key(rel, committed)
        if key:
            a[key] = digest
    for rel, digest in committed.items():
        b[rel] = digest
    only_committed = sorted(set(b) - set(a))
    only_fresh = sorted(set(a) - set(b))
    differing = [name for name in a if name in b and a[name] != b[name]]
    ok = not only_committed and not only_fresh and not differing
    row(out, "example: committed output", ok,
        "%d artefacts match" % len(a) if ok else
        "extra=%s missing=%s differing=%s"
        % (only_committed[:3], only_fresh[:3], differing[:4]))


def selfcheck(out, root):
    done = subprocess.run(
        [sys.executable, os.path.join(root, "scripts", "selfcheck.py"),
         "--input", os.path.join(root, "examples", "demo-case", "input"),
         "--work", os.path.join(root, ".t", "selfcheck")],
        cwd=root, capture_output=True, text=True)
    tail = [line for line in done.stdout.strip().splitlines()
            if "checks passed" in line]
    row(out, "selfcheck: audit + tampers", done.returncode == 0,
        tail[-1] if tail else done.stdout.strip().splitlines()[-1:])


def baseline(out, root, work_root):
    done = subprocess.run(
        [sys.executable, os.path.join(root, "scripts", "baseline.py"),
         "--input", os.path.join(root, "examples", "demo-case", "input"),
         "--work", os.path.join(work_root, "baseline")],
        cwd=root, capture_output=True, text=True)
    ok = done.returncode == 0
    row(out, "baseline: naive comparison", ok,
        "table in .baseline/baseline.json" if ok
        else done.stderr.strip()[-160:])


def engineless(out, root, work_root, built_at):
    target = fresh_dir(work_root, "no-engine")
    done = build(root, target, os.path.join(work_root, "work-noeng"), built_at,
                 extra=["--no-engine"])
    if done.returncode != 0:
        row(out, "engineless: honest partial", False,
            "exited %d: %s" % (done.returncode, done.stderr[-160:]))
        return
    result = matlib.read_json(os.path.join(target, "result.json"))
    ok = result.get("status") == "partial" and not result["boundaries"]["coverage"]["compile"] == "done"
    row(out, "engineless: honest partial", ok,
        "status=%s, gaps=%d" % (result.get("status"),
                                len(result.get("boundaries", {}).get("gaps", []))))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=ROOT)
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args(argv)
    root = os.path.abspath(args.root)

    committed = matlib.read_json(os.path.join(
        root, "examples", "demo-case", "output", "result.json"))
    built_at = committed.get("built_at") or "2026-01-01T00:00:00Z"

    results = []
    inventory(results, root)
    syntax(results, root)

    engine = texlib.find_engine()
    work_root = os.path.join(root, ".t", "reproduce")
    matlib.ensure_dir(work_root)
    if engine:
        fresh = deterministic(results, root, work_root, built_at)
        if fresh:
            matches_example(results, root, fresh)
        else:
            row(results, "example: committed output", False, "skipped, no fresh run")
    else:
        row(results, "deterministic: two runs", False,
            "SKIP: no TeX engine on PATH", skipped=True)
        row(results, "example: committed output", False,
            "SKIP: no TeX engine on PATH", skipped=True)
    selfcheck(results, root)
    baseline(results, root, work_root)
    engineless(results, root, work_root, built_at)

    counted = [item for item in results if not item["skipped"]]
    passed = sum(1 for item in counted if item["ok"])
    print("\n%d/%d rows passed%s"
          % (passed, len(counted),
             " (+%d skipped: no TeX engine)" % (len(results) - len(counted))
             if len(results) != len(counted) else ""))
    matlib.write_json(os.path.join(root, ".t", "reproduce-report.json"),
                      {"rows": results, "passed": passed, "total": len(counted),
                       "built_at": built_at})
    return 0 if passed == len(counted) else 1


if __name__ == "__main__":
    sys.exit(main())
