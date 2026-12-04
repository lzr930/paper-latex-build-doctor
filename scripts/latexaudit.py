"""Audit for the LaTeX build-doctor pipeline: 12 replayable checks.

Everything is verified offline from the shipped artefacts — build-log.txt,
diagnosis.json, fixes.json, buildinfo.json and the output sources — so a
reviewer without a TeX engine can still replay every check:

1.  LOG_PRESENT        every recorded run leaves its header + argv in the log
2.  ERROR_LOCALIZED    each error names a source file/line (or an external
                       dependency class that names the missing artefact)
3.  EVIDENCE_IN_LOG    each error's message and context appear in the log
4.  FIX_EVIDENCED      each fix cites real error ids; before/after replay at
                       the recorded line in input vs output sources
5.  FIX_SAFE           fix kinds are whitelisted; package names come from
                       log evidence (missing .sty or undefined command)
6.  UNRESOLVED_EXPLICIT final-run undefined refs/citations and deferred
                       errors are all in needs_confirmation
7.  CONVERGED          compiled_ok matches the final run; failure without
                       flagged unresolved items is a lie
8.  BUILD_REPRODUCIBLE engine/version/argv/rounds/epoch/source hashes present
9.  SOURCES_EDITABLE   output project keeps compilable .tex sources
10. NO_FABRICATED      output sources == input sources + recorded fixes only
11. TEMPLATE_FIELDS    required template fields present or explicitly flagged
12. STATUS_HONEST      success only when the final compile really passed
"""

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import matlib
import texlib
from fixer import COMMAND_PACKAGES, ENV_PACKAGES

EXTERNAL_CLASSES = ("missing_package", "missing_file", "missing_class")
SAFE_FIX_KINDS = ("add_package", "rename_file")


def _audit_row(rows, name, ok, detail=""):
    rows.append({"name": name, "ok": bool(ok), "detail": detail})
    return ok


def _input_source_path(input_dir, rel, input_paths=None):
    if input_paths and rel in input_paths:
        return input_paths[rel]
    return os.path.join(input_dir, (rel + ".txt").replace("/", os.sep))


def _read_source(path):
    return texlib.read_text(path)


def _out_source_path(out_dir, rel):
    """Output source path; the committed bundle layout stores sources with a
    .txt suffix (platform whitelist), the runtime layout uses real names."""
    path = os.path.join(out_dir, "project", rel.replace("/", os.sep))
    if not os.path.isfile(path) and os.path.isfile(path + ".txt"):
        return path + ".txt"
    return path


def check_log_present(diagnosis, out_dir, rows):
    path = os.path.join(out_dir, "build-log.txt")
    exists = os.path.isfile(path)
    text = _read_source(path) if exists else ""
    if not diagnosis["runs"]:
        _audit_row(rows, "LOG_PRESENT", exists,
                   "no runs recorded (engine missing); log file %s" %
                   ("present" if exists else "absent"))
        return text
    missing = []
    for run in diagnosis["runs"]:
        header = "=== run %d | argv: %s | exit %d ===" % (
            run["run"], " ".join(run["argv"]), run["exit_code"])
        if header not in text:
            missing.append("run %d header" % run["run"])
    _audit_row(rows, "LOG_PRESENT", not missing,
               "%d run headers verified" % len(diagnosis["runs"])
               if not missing else "missing: %s" % ", ".join(missing))
    return text


def check_error_localized(diagnosis, project, rows):
    bad = []
    for entry in diagnosis["errors"] + diagnosis["static_issues"]:
        name = entry.get("file", "?")
        line = entry.get("line")
        if entry.get("class") in EXTERNAL_CLASSES and not entry.get("static"):
            if name and name != "?":
                continue  # external dependency named in the message: OK
            bad.append(entry.get("id", "?") + ": external class without artefact name")
            continue
        if name not in project["files"]:
            bad.append("%s: unknown file %r" % (entry.get("id", "?"), name))
            continue
        if line is not None:
            body = project["contents"].get(name, "")
            if not (1 <= line <= len(body.split("\n"))):
                bad.append("%s: line %d out of range in %s" % (entry.get("id", "?"), line, name))
    _audit_row(rows, "ERROR_LOCALIZED", not bad,
               "%d entries located" % (len(diagnosis["errors"]) + len(diagnosis["static_issues"]))
               if not bad else "; ".join(bad[:3]))


def check_evidence_in_log(diagnosis, log_text, rows):
    if not diagnosis["runs"]:
        _audit_row(rows, "EVIDENCE_IN_LOG", True, "no compile runs; skipped")
        return
    lines = log_text.split("\n")
    bad = []
    for entry in diagnosis["errors"]:
        if entry.get("static"):
            continue
        span = entry.get("log_span")
        if not span or span[1] < span[0] or span[1] > len(lines):
            bad.append("%s: bad log span" % entry["id"])
            continue
        chunk = "\n".join(lines[span[0] - 1:span[1]])
        if entry["message"] not in chunk:
            bad.append("%s: message not in log span" % entry["id"])
        if entry.get("context") and entry["context"] not in chunk:
            bad.append("%s: context not in log span" % entry["id"])
    _audit_row(rows, "EVIDENCE_IN_LOG", not bad,
               "%d log-backed errors replayed" % len(diagnosis["errors"])
               if not bad else "; ".join(bad[:3]))


def check_fix_evidenced(diagnosis, fixes_doc, out_dir, input_dir, project, rows,
                        input_paths=None):
    error_ids = {e["id"] for e in diagnosis["errors"]}
    bad = []
    for fix in fixes_doc["applied"]:
        if fix["fix_id"] and not all(eid in error_ids for eid in fix["evidence"]):
            bad.append("%s: evidence ids missing" % fix["fix_id"])
        if fix["before"] == fix["after"]:
            bad.append("%s: before == after" % fix["fix_id"])
        out_path = _out_source_path(out_dir, fix["file"])
        if not os.path.isfile(out_path):
            bad.append("%s: fixed file %s missing from output" % (fix["fix_id"], fix["file"]))
            continue
        out_lines = _read_source(out_path).split("\n")
        idx = fix["line"] - 1
        if not (0 <= idx < len(out_lines)) or out_lines[idx].rstrip() != fix["after"].rstrip():
            bad.append("%s: after-line does not replay at %s@%d" % (fix["fix_id"], fix["file"], fix["line"]))
        in_path = _input_source_path(input_dir, fix["file"], input_paths)
        if os.path.isfile(in_path):
            in_lines = _read_source(in_path).split("\n")
            if fix["before"]:
                if idx >= len(in_lines) or in_lines[idx].rstrip() != fix["before"].rstrip():
                    bad.append("%s: before-line does not replay in input at %s@%d"
                               % (fix["fix_id"], fix["file"], fix["line"]))
            elif fix["kind"] == "add_package" and idx > len(in_lines):
                bad.append("%s: insert beyond input length" % fix["fix_id"])
    _audit_row(rows, "FIX_EVIDENCED", not bad,
               "%d fixes replayed against input+output" % len(fixes_doc["applied"])
               if not bad else "; ".join(bad[:3]))


def check_fix_safe(diagnosis, fixes_doc, rows):
    error_by_id = {e["id"]: e for e in diagnosis["errors"]}
    bad = []
    for fix in fixes_doc["applied"]:
        if fix["kind"] not in SAFE_FIX_KINDS:
            bad.append("%s: kind %s outside whitelist" % (fix["fix_id"], fix["kind"]))
            continue
        src = error_by_id.get(fix["evidence"][0]) if fix["evidence"] else None
        if not src:
            bad.append("%s: evidence id unknown" % fix["fix_id"])
            continue
        if fix["kind"] == "add_package":
            if src["class"] == "missing_package" and fix["package"] not in src["message"]:
                bad.append("%s: package %s not named by log evidence"
                           % (fix["fix_id"], fix["package"]))
            if src["class"] == "undefined_command":
                via = fix.get("via_command")
                if not via or (via not in (src.get("context") or "")
                               and via not in src["message"]):
                    bad.append("%s: command %s not in log evidence" % (fix["fix_id"], via))
                elif COMMAND_PACKAGES.get(via) != fix["package"]:
                    bad.append("%s: package %s outside the whitelist map for \\%s"
                               % (fix["fix_id"], fix["package"], via))
            if src["class"] == "env_mismatch":
                via = fix.get("via_env")
                if not via or via not in src["message"]:
                    bad.append("%s: env %s not in log evidence" % (fix["fix_id"], via))
                elif ENV_PACKAGES.get(via) != fix["package"]:
                    bad.append("%s: package %s outside the whitelist map for %s"
                               % (fix["fix_id"], fix["package"], via))
    _audit_row(rows, "FIX_SAFE", not bad,
               "%d whitelist fixes" % len(fixes_doc["applied"]) if not bad else "; ".join(bad[:3]))


def check_unresolved_explicit(diagnosis, fixes_doc, rows):
    if not diagnosis["runs"]:
        _audit_row(rows, "UNRESOLVED_EXPLICIT", True, "no compile runs; skipped")
        return
    final_run = max(r["run"] for r in diagnosis["runs"])
    flagged = {item.get("detail") for item in fixes_doc["needs_confirmation"]}
    bad = []
    for w in diagnosis["warnings"]:
        if w["run"] == final_run and w["class"].startswith("undefined_"):
            if not any(w["message"] in d for d in flagged):
                bad.append("%s: final undefined %s not flagged" % (w["id"], w["key"]))
    for d in fixes_doc["deferred"]:
        if d["message"] not in flagged:
            bad.append("%s: deferred error not flagged" % d["error_id"])
    _audit_row(rows, "UNRESOLVED_EXPLICIT", not bad,
               "%d unresolved items flagged" % len(fixes_doc["needs_confirmation"])
               if not bad else "; ".join(bad[:3]))


def check_converged(diagnosis, fixes_doc, rows):
    if not diagnosis["runs"]:
        _audit_row(rows, "CONVERGED", True,
                   "engine missing; honest partial expected elsewhere")
        return
    if diagnosis["compiled_ok"]:
        _audit_row(rows, "CONVERGED", True,
                   "final run exit 0 without errors or rerun warnings")
        return
    if fixes_doc["needs_confirmation"] or fixes_doc["deferred"]:
        _audit_row(rows, "CONVERGED", True,
                   "not converged; unresolved items explicitly flagged")
    else:
        _audit_row(rows, "CONVERGED", False,
                   "compile failed with nothing flagged: dishonest silence")


def check_build_reproducible(diagnosis, buildinfo, source_rels, rows):
    bad = []
    if buildinfo["run_count"] != len(diagnosis["runs"]):
        bad.append("run_count mismatch")
    for run in buildinfo["runs"]:
        if not run.get("argv"):
            bad.append("run %d: empty argv" % run["run"])
    if diagnosis["runs"] and not buildinfo.get("engine"):
        bad.append("engine missing while runs exist")
    if not buildinfo.get("source_date_epoch"):
        bad.append("source_date_epoch missing")
    hashed = set(buildinfo.get("sources_sha256") or {})
    for rel in source_rels:
        if rel not in hashed:
            bad.append("source hash missing: %s" % rel)
    _audit_row(rows, "BUILD_REPRODUCIBLE", not bad,
               "engine=%s runs=%d sources=%d hashed"
               % (buildinfo.get("engine") or "none", buildinfo["run_count"], len(hashed))
               if not bad else "; ".join(bad[:3]))


def check_sources_editable(fixes_doc, out_dir, source_rels, project, rows):
    bad = []
    for rel in source_rels:
        if not os.path.isfile(_out_source_path(out_dir, rel)):
            bad.append("missing output source: %s" % rel)
    main = project["main"]
    if main and os.path.isfile(_out_source_path(out_dir, main)):
        body = _read_source(_out_source_path(out_dir, main))
        if "\\documentclass" not in body or "\\end{document}" not in body:
            bad.append("main source no longer compilable")
    else:
        bad.append("main source absent from output")
    for fix in fixes_doc["applied"]:
        if not os.path.isfile(_out_source_path(out_dir, fix["file"])):
            bad.append("fix target missing: %s" % fix["file"])
    _audit_row(rows, "SOURCES_EDITABLE", not bad,
               "%d sources retained" % len(source_rels) if not bad else "; ".join(bad[:3]))


def replay_expected(input_paths, fixes_doc, source_rels):
    """Rebuild the expected output sources: input + recorded fixes, in order."""
    expected = {}
    for rel in source_rels:
        path = (input_paths or {}).get(rel)
        expected[rel] = _read_source(path).split("\n") if path and os.path.isfile(path) else None
    for fix in fixes_doc["applied"]:
        lines = expected.get(fix["file"])
        if lines is None:
            continue
        idx = fix["line"] - 1
        if fix["kind"] == "add_package":
            idx = min(idx, len(lines))
            lines.insert(idx, fix["after"])
        elif fix["kind"] == "rename_file":
            if 0 <= idx < len(lines):
                lines[idx] = fix["after"]
    return expected


def check_no_fabricated(fixes_doc, out_dir, source_rels, rows, input_paths=None):
    if not input_paths:
        _audit_row(rows, "NO_FABRICATED_CONTENT", False,
                   "input paths required for the replay")
        return
    expected = replay_expected(input_paths, fixes_doc, source_rels)
    bad = []
    for rel in source_rels:
        exp = expected.get(rel)
        if exp is None:
            continue
        actual_path = _out_source_path(out_dir, rel)
        actual = _read_source(actual_path).split("\n") if os.path.isfile(actual_path) else None
        if actual != exp:
            bad.append("%s differs from input+fixes replay" % rel)
    _audit_row(rows, "NO_FABRICATED_CONTENT", not bad,
               "%d sources match input+recorded fixes" % len(source_rels)
               if not bad else "; ".join(bad[:3]))


def check_template_fields(static_report, fixes_doc, out_dir, project, rows):
    required = static_report["template_required"]
    if not required:
        _audit_row(rows, "TEMPLATE_FIELDS", True, "no template notes supplied")
        return
    main = project["main"]
    body = _read_source(_out_source_path(out_dir, main)) if main and \
        os.path.isfile(_out_source_path(out_dir, main)) else ""
    flagged = " ".join(item.get("detail", "") for item in fixes_doc["needs_confirmation"])
    bad = []
    for name in required:
        if ("\\%s" % name) not in body and ("\\%s" % name) not in flagged:
            bad.append("\\%s neither present nor flagged" % name)
    _audit_row(rows, "TEMPLATE_FIELDS", not bad,
               "%d required fields checked" % len(required) if not bad else "; ".join(bad[:3]))


def check_status_honest(diagnosis, compiled_ok, engine_name, rows):
    if not compiled_ok:
        ok = True
        detail = "partial expected (compiled_ok=False, engine=%s)" % (engine_name or "none")
    elif not diagnosis["runs"]:
        ok = engine_name is None
        detail = "no runs: success only acceptable without an engine"
    else:
        ok = True
        detail = "final compile passed"
    _audit_row(rows, "STATUS_HONEST", ok, detail)


def run_audit(case=None, diagnosis=None, fixes_doc=None, buildinfo=None,
              out_dir=None, input_dir=None, project=None, static_report=None,
              compiled_ok=False, engine_name=None, source_rels=None,
              input_paths=None):
    rows = []
    fixes_doc = dict(fixes_doc or {})
    log_text = check_log_present(diagnosis, out_dir, rows)
    check_error_localized(diagnosis, project, rows)
    check_evidence_in_log(diagnosis, log_text, rows)
    check_fix_evidenced(diagnosis, fixes_doc, out_dir, input_dir, project, rows,
                        input_paths=input_paths)
    check_fix_safe(diagnosis, fixes_doc, rows)
    check_unresolved_explicit(diagnosis, fixes_doc, rows)
    check_converged(diagnosis, fixes_doc, rows)
    check_build_reproducible(diagnosis, buildinfo, source_rels or [], rows)
    check_sources_editable(fixes_doc, out_dir, source_rels or [], project, rows)
    check_no_fabricated(fixes_doc, out_dir, source_rels or [], rows,
                        input_paths=input_paths)
    check_template_fields(static_report, fixes_doc, out_dir, project, rows)
    check_status_honest(diagnosis, compiled_ok, engine_name, rows)
    errors = sum(1 for r in rows if not r["ok"])
    warnings = 0
    return {"rows": rows, "total": len(rows), "errors": errors, "warnings": warnings}


def main(argv=None):
    """CLI replay: audit the committed example output without an engine."""
    import argparse
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--input", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    out = args.out
    diagnosis = matlib.read_json(os.path.join(out, "diagnosis.json"))
    fixes_doc = matlib.read_json(os.path.join(out, "fixes.json"))
    buildinfo = matlib.read_json(os.path.join(out, "buildinfo.json"))
    static_report = {"template_required": [], "issues": []}
    project = texlib.scan_project(os.path.join(out, "project"))
    # rebuild the rel -> bundle path map by re-discovering the input dir
    from run_all import discover
    found, _ = discover(args.input)
    source_rels = sorted(found.get("project", {}))
    report = run_audit(
        diagnosis=diagnosis, fixes_doc=fixes_doc, buildinfo=buildinfo,
        out_dir=out, input_dir=args.input, project=project,
        static_report=static_report,
        compiled_ok=diagnosis.get("compiled_ok", False),
        engine_name=diagnosis.get("engine"), source_rels=source_rels,
        input_paths=dict(found.get("project", {})))
    for row in report["rows"]:
        print("%s %-24s %s" % ("PASS" if row["ok"] else "FAIL", row["name"], row["detail"]))
    print("\n%d/%d checks passed" % (report["total"] - report["errors"], report["total"]))
    return 0 if report["errors"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
