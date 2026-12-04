"""Self-check: replay the audit on the committed example, then prove the
audit resists tampering.

    python scripts/selfcheck.py --input examples/demo-case/input \
        --work .t/selfcheck [--out examples/demo-case/output]

Part 1 replays all audit checks against the committed example artefacts
(build-log.txt + diagnosis.json + fixes.json + buildinfo.json + output
sources) — everything is offline, no TeX engine required. Part 2 applies
tampers to copies and requires the audit to catch each one: stripped
locators, fabricated messages, evidence-free fixes, hidden unresolved
items, silent compile failure, fabricated source edits, and so on.
Exit 0 only when the replay is clean and every tamper is caught.
"""

import argparse
import copy
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import matlib
import texlib
import latexaudit
import static as static_mod

TAMPER_CASES = 15


def audit_case(out_dir, input_dir):
    diagnosis = matlib.read_json(os.path.join(out_dir, "diagnosis.json"))
    fixes_doc = matlib.read_json(os.path.join(out_dir, "fixes.json"))
    buildinfo = matlib.read_json(os.path.join(out_dir, "buildinfo.json"))
    template_notes = None
    for name in os.listdir(input_dir):
        if name.lower().startswith("template"):
            template_notes = matlib.read_text(os.path.join(input_dir, name))
    required = static_mod.parse_template_fields(template_notes or "")
    static_report = {"template_required": required, "issues": []}
    project = texlib.scan_project(os.path.join(out_dir, "project"))
    from run_all import discover
    found, _ = discover(input_dir)
    source_rels = sorted(found.get("project", {}))
    return latexaudit.run_audit(
        diagnosis=diagnosis, fixes_doc=fixes_doc, buildinfo=buildinfo,
        out_dir=out_dir, input_dir=input_dir, project=project,
        static_report=static_report,
        compiled_ok=diagnosis.get("compiled_ok", False),
        engine_name=diagnosis.get("engine"), source_rels=source_rels,
        input_paths=dict(found.get("project", {})))


def prepare_cases(work, out_dir):
    """One fresh copy of the committed output per tamper case (overwritten
    in place, no bulk deletes)."""
    matlib.ensure_dir(work)
    cases = []
    for no in range(1, TAMPER_CASES + 1):
        target = os.path.join(work, "case-%02d" % no)
        shutil.copytree(out_dir, target, dirs_exist_ok=True)
        cases.append(target)
    return cases


def edit_json(path, mutate):
    doc = matlib.read_json(path)
    mutate(doc)
    matlib.write_json(path, doc)


def edit_text(path, mutate):
    matlib.write_text(path, mutate(matlib.read_text(path)))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True)
    parser.add_argument("--work", default=".t/selfcheck")
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)
    out_dir = args.out or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "examples", "demo-case", "output")

    results = []

    def expect(name, ok, detail=""):
        results.append((name, bool(ok), detail))
        print("%s %-40s %s" % ("PASS" if ok else "FAIL", name, detail))
        return ok

    # ---- part 1: clean replay on the committed example ----------------------
    report = audit_case(out_dir, args.input)
    expect("replay: committed example audits clean", report["errors"] == 0,
           "%d checks, %d error" % (report["total"], report["errors"]))
    expect("replay: check count stable", report["total"] >= 12,
           "%d checks" % report["total"])

    cases = prepare_cases(args.work, out_dir)

    def run_case(no):
        return audit_case(cases[no - 1], args.input)

    def caught(rep, names):
        return any(not r["ok"] and r["name"] in names for r in rep["rows"])

    # 1: error line pushed out of range
    edit_json(os.path.join(cases[0], "diagnosis.json"),
              lambda d: d["errors"][0].__setitem__("line", 9999))
    expect("tamper: corrupt error line caught",
           caught(run_case(1), {"ERROR_LOCALIZED"}))
    # 2: error message no longer in the log
    edit_json(os.path.join(cases[1], "diagnosis.json"),
              lambda d: d["errors"][0].__setitem__("message", "Totally different error."))
    expect("tamper: fabricated error message caught",
           caught(run_case(2), {"EVIDENCE_IN_LOG"}))
    # 3: log span detached from the log
    edit_json(os.path.join(cases[2], "diagnosis.json"),
              lambda d: d["errors"][0].__setitem__("log_span", [9000, 9999]))
    expect("tamper: detached log span caught",
           caught(run_case(3), {"EVIDENCE_IN_LOG"}))
    # 4: fix evidence id points nowhere
    edit_json(os.path.join(cases[3], "fixes.json"),
              lambda d: d["applied"][0].__setitem__("evidence", ["err_ghost_99"]))
    expect("tamper: ghost fix evidence caught",
           caught(run_case(4), {"FIX_EVIDENCED", "FIX_SAFE"}))
    # 5: fix after-line no longer matches the output source
    edit_json(os.path.join(cases[4], "fixes.json"),
              lambda d: d["applied"][0].__setitem__("after", "\\usepackage{frobnicate}"))
    expect("tamper: drifted fix after-line caught",
           caught(run_case(5), {"FIX_EVIDENCED"}))
    # 6: before == after
    doc = matlib.read_json(os.path.join(cases[5], "fixes.json"))
    doc["applied"][0]["before"] = doc["applied"][0]["after"]
    matlib.write_json(os.path.join(cases[5], "fixes.json"), doc)
    expect("tamper: no-op fix caught", caught(run_case(6), {"FIX_EVIDENCED"}))
    # 7: fix kind outside the whitelist
    edit_json(os.path.join(cases[6], "fixes.json"),
              lambda d: d["applied"][0].__setitem__("kind", "rewrite_content"))
    expect("tamper: non-whitelisted fix kind caught",
           caught(run_case(7), {"FIX_SAFE"}))
    # 8: package name not backed by log evidence
    edit_json(os.path.join(cases[7], "fixes.json"),
              lambda d: d["applied"][0].__setitem__("package", "nevermentioned"))
    expect("tamper: unevidenced package caught",
           caught(run_case(8), {"FIX_SAFE"}))
    # 9: unresolved citation hidden from needs_confirmation
    edit_json(os.path.join(cases[8], "fixes.json"),
              lambda d: d.__setitem__("needs_confirmation", []))
    expect("tamper: hidden unresolved citation caught",
           caught(run_case(9), {"UNRESOLVED_EXPLICIT"}))
    # 10: buildinfo argv stripped
    edit_json(os.path.join(cases[9], "buildinfo.json"),
              lambda d: [r.__setitem__("argv", []) for r in d["runs"]])
    expect("tamper: stripped build commands caught",
           caught(run_case(10), {"BUILD_REPRODUCIBLE"}))
    # 11: source hash removed from the manifest
    edit_json(os.path.join(cases[10], "buildinfo.json"),
              lambda d: d["sources_sha256"].pop(next(iter(d["sources_sha256"]))))
    expect("tamper: missing source hash caught",
           caught(run_case(11), {"BUILD_REPRODUCIBLE"}))
    # 12: a fabricated edit in the output source (not covered by any fix)
    def add_line(text):
        return text.replace("\\begin{document}",
                            "\\begin{document}\n\\sneaky{fabricated}", 1)
    main_src = os.path.join(cases[11], "project", "main.tex")
    if not os.path.isfile(main_src):
        main_src += ".txt"
    edit_text(main_src, add_line)
    expect("tamper: fabricated source edit caught",
           caught(run_case(12), {"NO_FABRICATED_CONTENT"}))
    # 13: compile log run header removed
    edit_text(os.path.join(cases[12], "build-log.txt"),
              lambda t: t.replace("=== run 1 |", "=== (hidden) run 1 |", 1))
    expect("tamper: removed run header caught",
           caught(run_case(13), {"LOG_PRESENT"}))
    # 14: silent failure — compiled_ok=False with nothing flagged
    def silence(d):
        d["compiled_ok"] = False
    edit_json(os.path.join(cases[13], "diagnosis.json"), silence)
    edit_json(os.path.join(cases[13], "fixes.json"),
              lambda d: d.__setitem__("needs_confirmation", []))
    expect("tamper: silent compile failure caught",
           caught(run_case(14), {"CONVERGED"}))
    # 15: template field neither present nor flagged
    def drop_keywords(d):
        d["needs_confirmation"] = [i for i in d["needs_confirmation"]
                                   if i.get("kind") != "template_field"]
    edit_json(os.path.join(cases[14], "fixes.json"), drop_keywords)
    expect("tamper: unflagged template field caught",
           caught(run_case(15), {"TEMPLATE_FIELDS"}))

    passed = sum(1 for _, ok, _ in results if ok)
    print("\n%d/%d checks passed" % (passed, len(results)))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
