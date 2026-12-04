"""Naive baseline: the agent that stops at the first error line.

It reads the compile log, prints the first `!` message and gives up —
no file/line attribution, no fixes, no unresolved-item bookkeeping, no
build commands. The comparison table shows what the audited pipeline adds
on the very same log: localisation, evidenced fixes, explicit unresolved
items and a reproducible build record. Runs offline from the committed
build-log.txt; no TeX engine required.
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import matlib
import texlib
import latexaudit
from run_all import discover


def first_error(log_text):
    for line in log_text.split("\n"):
        if line.startswith("! "):
            return line[2:].strip()
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True)
    parser.add_argument("--out", default=None,
                        help="committed example output (for the comparison side)")
    parser.add_argument("--work", required=True)
    args = parser.parse_args(argv)
    out_dir = args.out or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "examples", "demo-case", "output")

    log_text = matlib.read_text(os.path.join(out_dir, "build-log.txt"))
    msg = first_error(log_text)

    # naive artefacts: one unlocalised error, no fixes, no bookkeeping
    diagnosis = {
        "engine": "pdflatex (assumed)", "compiled_ok": False,
        "runs": [{"run": 1, "exit_code": 1, "argv": [], "log_span": None,
                  "errors": ["err_01"], "warnings": [], "fixes_applied": []}],
        "errors": [{"id": "err_01", "run": 1, "severity": "error",
                    "class": "other", "message": msg or "compile failed",
                    "file": None, "line": None, "context": "", "primary": True}],
        "warnings": [], "static_issues": [],
    }
    fixes_doc = {"applied": [], "deferred": [], "needs_confirmation": []}
    buildinfo = {
        "engine": "pdflatex (assumed)", "engine_version": "?",
        "source_date_epoch": None,
        "runs": [{"run": 1, "argv": [], "exit_code": 1}],
        "run_count": 1, "sources_sha256": {}, "pdf": {"name": None, "sha256": None},
        "main_file": "main.tex", "class": "article",
    }
    template_notes = None
    for name in os.listdir(args.input):
        if name.lower().startswith("template"):
            template_notes = matlib.read_text(os.path.join(args.input, name))
    static_report = {"template_required": [], "issues": []}
    found, _ = discover(args.input)
    project = texlib.scan_project(os.path.join(out_dir, "project"))
    source_rels = sorted(found["project"])
    rep_naive = latexaudit.run_audit(
        diagnosis=diagnosis, fixes_doc=fixes_doc, buildinfo=buildinfo,
        out_dir=out_dir, input_dir=args.input, project=project,
        static_report=static_report, compiled_ok=False,
        engine_name="pdflatex", source_rels=source_rels,
        input_paths=dict(found["project"]))
    rep_full = latexaudit.run_audit(
        diagnosis=matlib.read_json(os.path.join(out_dir, "diagnosis.json")),
        fixes_doc=matlib.read_json(os.path.join(out_dir, "fixes.json")),
        buildinfo=matlib.read_json(os.path.join(out_dir, "buildinfo.json")),
        out_dir=out_dir, input_dir=args.input, project=project,
        static_report={"template_required": [], "issues": []},
        compiled_ok=True, engine_name="tectonic",
        source_rels=source_rels, input_paths=dict(found["project"]))

    full_fixes = matlib.read_json(os.path.join(out_dir, "fixes.json"))
    full_diag = matlib.read_json(os.path.join(out_dir, "diagnosis.json"))
    full_build = matlib.read_json(os.path.join(out_dir, "buildinfo.json"))
    rows = [
        ("errors localized to file@line", 0,
         sum(1 for e in full_diag["errors"] if e.get("file") and e.get("line"))),
        ("fixes with log evidence", 0, len(full_fixes["applied"])),
        ("unresolved items flagged for the author", 0,
         len(full_fixes["needs_confirmation"])),
        ("build commands recorded", 0, full_build["run_count"]),
        ("audit errors", rep_naive["errors"], rep_full["errors"]),
        ("declared status", "silent failure",
         "success + needs_confirmation" if full_build["run_count"] else "partial"),
    ]
    lines = ["| metric | naive (stop at first error) | this pipeline |", "|---|---|"]
    for name, a, b in rows:
        lines.append("| %s | %s | %s |" % (name, a, b))
    print("\n".join(lines))

    matlib.ensure_dir(args.work)
    matlib.write_json(os.path.join(args.work, "baseline.json"),
                      {"rows": rows, "naive_audit_errors": rep_naive["errors"],
                       "full_audit_errors": rep_full["errors"]})
    return 0


if __name__ == "__main__":
    sys.exit(main())
