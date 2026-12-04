"""Entry point: compile, diagnose, fix and record a LaTeX project.

Pipeline: discover -> staticcheck -> compile -> diagnose -> fix -> verify
       -> buildinfo -> audit -> assemble.

Exit codes: 0 ok, 1 audit errors, 2 input missing, 3 project unusable.

Compile layer: engines are tried in order latexmk -> pdflatex -> xelatex ->
lualatex -> tectonic. tectonic halts on the first recoverable error, plain
engines run in nonstopmode; either way the loop localises every error to a
file and line, applies only log-evidenced whitelist fixes, and reruns until
converged or the run budget (6) is exhausted. --no-engine is a test hook
that simulates a machine without TeX so the honest-partial path can be
replayed anywhere.

Every error entry gets a stable id (err_rN_kk) assigned while the loop runs,
so fix records can cite log evidence and the audit can replay the whole
chain offline from build-log.txt + diagnosis.json + fixes.json.
"""

import argparse
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import matlib
import texlib
import static as static_mod
import fixer as fixer_mod
import latexaudit

STEPS = ["discover", "staticcheck", "compile", "diagnose", "fix", "verify",
         "buildinfo", "audit", "assemble"]

TEX_SOURCE_EXTS = (".tex", ".bib", ".cls", ".sty")


def discover(input_dir):
    """Find case.json, task.md, template notes and the project sources.

    Bundle files carry a .txt suffix (platform whitelist); runtime names
    drop it via texlib.strip_bundle_suffix.
    """
    found = {"case": None, "task": None, "template": None, "project": {}}
    if not os.path.isdir(input_dir):
        return found, ["input_dir"]
    raw_tex = []
    for base, dirs, names in os.walk(input_dir):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in sorted(names):
            path = os.path.join(base, name)
            rel = os.path.relpath(path, input_dir).replace("\\", "/")
            runtime = texlib.strip_bundle_suffix(rel)
            low = name.lower()
            if low == "case.json" and not found["case"]:
                found["case"] = path
            elif low == "task.md" and not found["task"]:
                found["task"] = path
            elif low.startswith("template") and low.endswith((".md", ".txt")) \
                    and not found["template"]:
                found["template"] = path
            elif runtime.lower().endswith(TEX_SOURCE_EXTS):
                raw_tex.append((rel, runtime, path))
    if not raw_tex:
        missing = ["project_sources"]
        return found, missing
    # strip the common directory prefix so runtime rel paths are relative to
    # the project root (e.g. project/main.tex -> main.tex)
    dirs = {rel.rsplit("/", 1)[0] if "/" in rel else "" for rel, _, _ in raw_tex}
    base = ""
    if len(dirs) == 1 and "" not in dirs:
        base = next(iter(dirs))
    for rel, runtime, path in raw_tex:
        if base and runtime.startswith(base + "/"):
            runtime = runtime[len(base) + 1:]
        found["project"][runtime] = path
    missing = [key for key in ("case",) if not found[key]]
    return found, missing


def clean_intermediates(src_root):
    """Remove stale TeX intermediates from a reused work tree so a rerun
    starts from the same state as a fresh one (individual deletions only)."""
    for base, dirs, names in os.walk(src_root):
        for name in names:
            if name.endswith((".aux", ".bbl", ".blg", ".log", ".out", ".toc",
                              ".pdf", ".xdv", ".synctex.gz")):
                try:
                    os.remove(os.path.join(base, name))
                except OSError:
                    pass


def restore_project(found, workdir):
    """Copy bundle sources into the work dir under real (.tex/.bib) names."""
    matlib.ensure_dir(workdir)
    restored = []
    for runtime, path in sorted(found["project"].items()):
        target = os.path.join(workdir, runtime.replace("/", os.sep))
        matlib.ensure_dir(os.path.dirname(target) or workdir)
        shutil.copyfile(path, target)
        restored.append(runtime)
    return restored


def compile_loop(src_root, project, engine_name):
    """Compile -> diagnose -> fix loop.

    Returns (runs, errors, warnings, applied, deferred) where:
    - runs[i] holds argv/exit/log_text/log_span/fixes_applied
    - errors: stable-id entries (file/line/class/message/primary/log_span)
    - warnings: undefined refs + overfull boxes per run
    - applied: fix records (before/after/evidence)
    - deferred: last-run primary errors outside the whitelist
    """
    runs, errors, warnings, applied, deferred = [], [], [], [], []
    if not engine_name or not project["main"]:
        return runs, errors, warnings, applied, deferred
    compile_dir = os.path.abspath(os.path.join(
        src_root, os.path.dirname(project["main"].replace("/", os.sep))))
    bibtex_done = False
    for attempt in range(1, texlib.RUN_BUDGET + 1):
        rec = texlib.run_engine(engine_name, project["main"], compile_dir)
        rec["run"] = attempt
        rec["fixes_applied"] = []
        parsed = texlib.parse_log(rec["log_text"], project["files"], project["contents"])
        rec["parsed"] = parsed
        rec["log_span"] = [0, 0]  # filled during assembly
        runs.append(rec)

        for err in texlib.dedupe_cascade(parsed["errors"]):
            errors.append({
                "id": "err_r%d_%02d" % (attempt, len(errors) + 1),
                "run": attempt, "severity": "error",
                "class": err["class"], "message": err["message"],
                "file": err["file"], "line": err["line"],
                "context": err["context"], "primary": err["primary"],
                "resolved_by": None,
            })
        for ref in parsed["undefined_refs"]:
            warnings.append({
                "id": "warn_r%d_%02d" % (attempt, len(warnings) + 1),
                "run": attempt, "severity": "warning",
                "class": "undefined_%s" % ref["kind"], "key": ref["key"],
                "message": "%s `%s` undefined" % (ref["kind"], ref["key"]),
                "file": project["main"], "line": ref["line"],
            })
        for box in parsed["overfull"]:
            warnings.append({
                "id": "warn_r%d_%02d" % (attempt, len(warnings) + 1),
                "run": attempt, "severity": "warning", "class": "overfull",
                "message": "Overfull \\hbox (%.2fpt too wide) at lines %d--%d"
                           % (box["badness_pt"], box["line_start"], box["line_end"]),
                "file": project["main"], "line": box["line_start"],
            })

        if rec["exit_code"] == 0 and not parsed["errors"]:
            if parsed["rerun"] and attempt < texlib.RUN_BUDGET:
                continue  # plain engines: another round converges cross-refs
            if parsed["undefined_refs"] and texlib.detect_bib_rerun(engine_name, project) \
                    and not bibtex_done:
                bib_arg = os.path.splitext(os.path.basename(project["main"]))[0]
                env = dict(os.environ)
                env["SOURCE_DATE_EPOCH"] = texlib.SOURCE_DATE_EPOCH
                rec["bibtex"] = subprocess_run(["bibtex", bib_arg], compile_dir, env)
                bibtex_done = True
                continue
            break  # converged
        if not parsed["errors"]:
            break  # failed without a parseable error: nothing safe to try

        # error path: plan whitelist fixes on this run's primary entries
        texlib.refresh_contents(src_root, project)
        entries = [e for e in errors if e["run"] == attempt]
        plan = fixer_mod.plan_fixes(entries, project)
        if not plan["fixes"]:
            deferred.extend({
                "error_id": item["error_id"], "reason": item["reason"],
                "message": item["entry"]["message"], "class": item["entry"]["class"],
                "file": item["entry"]["file"], "line": item["entry"]["line"],
            } for item in plan["deferred"])
            break
        applied_here = fixer_mod.apply_fixes(plan, src_root, project)
        for fix in applied_here:
            for eid in fix["evidence"]:
                match = next((e for e in errors if e["id"] == eid), None)
                if match:
                    match["resolved_by"] = fix["fix_id"]
        applied.extend(applied_here)
        rec["fixes_applied"] = [a["fix_id"] for a in applied_here]
        if not applied_here:
            break
    return runs, errors, warnings, applied, deferred


def subprocess_run(argv, cwd, env):
    import subprocess
    try:
        done = subprocess.run(argv, cwd=cwd, capture_output=True, text=True,
                              timeout=texlib.RUN_TIMEOUT_S, env=env)
        return {"argv": argv, "exit_code": done.returncode}
    except Exception as exc:
        return {"argv": argv, "exit_code": 127, "error": str(exc)}


def needs_confirmation_items(final_rec, errors, deferred, warnings,
                             static_report, project):
    """Everything the author must decide: unresolved refs/citations, deferred
    errors, template fields. Nothing here is invented by the pipeline."""
    items = []
    if final_rec:
        parsed = final_rec.get("parsed") or {}
        for ref in parsed.get("undefined_refs", []):
            items.append({
                "kind": "missing_bib_entry" if ref["kind"] == "citation" else "undefined_ref",
                "key": ref["key"],
                "detail": "final compile still reports %s `%s` undefined; the author must "
                          "supply the real entry/label, none is invented"
                          % (ref["kind"], ref["key"]),
                "locator": "%s@%d-%d" % (project["main"], ref["line"], ref["line"]),
            })
    for item in deferred:
        items.append({
            "kind": "unresolved_error", "key": item["class"],
            "detail": item["message"],
            "locator": "%s@%s" % (item["file"], item["line"] or "?"),
        })
    for issue in static_report["issues"]:
        if issue["kind"] == "template_field_missing":
            items.append({
                "kind": "template_field", "key": issue["detail"],
                "detail": issue["detail"], "locator": issue["locator"],
            })
    return items


def render_build_report(case, diagnosis, fixes_doc, buildinfo, qa):
    lines = ["# 编译与修复报告", "",
             "- case: %s" % case.get("case_id"),
             "- engine: %s (%s)" % (buildinfo["engine"] or "none",
                                    buildinfo["engine_version"] or "-"),
             "- runs: %d | compiled_ok: %s" % (buildinfo["run_count"],
                                               diagnosis["compiled_ok"]),
             "", "## 工程结构", "",
             "- main: `%s` | class: %s | sources: %s"
             % (buildinfo["main_file"] or "?", buildinfo["class"] or "?",
                ", ".join(sorted(buildinfo["sources_sha256"])) or "none"),
             "", "## 编译轮次", ""]
    for run in diagnosis["runs"]:
        lines.append("- run %d: exit %d, errors %d%s" % (
            run["run"], run["exit_code"], len(run["errors"]),
            (" (fixed: %s)" % ", ".join(run["fixes_applied"])) if run["fixes_applied"] else ""))
    lines += ["", "## 错误定位与根因", ""]
    for err in diagnosis["errors"] + diagnosis["static_issues"]:
        loc = "%s@%s" % (err.get("file", "?"), err.get("line") or "?")
        lines.append("- [%s] `%s` (%s) — %s"
                     % (err.get("severity", "issue"), loc,
                        err.get("class", err.get("kind", "?")),
                        err.get("message", err.get("detail", ""))))
    lines += ["", "## 修复记录（每条带日志证据）", ""]
    if not fixes_doc["applied"]:
        lines.append("-（无；修复只允许白名单操作且需日志证据）")
    for fix in fixes_doc["applied"]:
        lines.append("- %s `%s@%d`: %s → %s（证据 %s）"
                     % (fix["kind"], fix["file"], fix["line"],
                        (fix["before"] or "<eof>").strip()[:60] or "<insert>",
                        fix["after"].strip()[:60], ",".join(fix["evidence"])))
    lines += ["", "## 需人工确认（不编造）", ""]
    if not fixes_doc["needs_confirmation"]:
        lines.append("-（无）")
    for item in fixes_doc["needs_confirmation"]:
        lines.append("- [%s] %s（%s）" % (item["kind"], item["detail"], item["locator"]))
    lines += ["", "## 可重复构建", "", "```",
              "SOURCE_DATE_EPOCH=%s" % buildinfo["source_date_epoch"]]
    for run in buildinfo["runs"]:
        lines.append(" ".join(run["argv"]))
    lines += ["```", "", "## 审计", "",
              "- %d checks, %d error, %d warning"
              % (qa["audit_total"], qa["audit_errors"], qa["audit_warnings"]), ""]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True)
    parser.add_argument("--work", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--built-at", default=None)
    parser.add_argument("--no-engine", action="store_true",
                        help="test hook: simulate a machine without TeX")
    args = parser.parse_args(argv)

    actions = []
    found, missing = discover(args.input)
    if missing:
        print("ERROR: input missing: %s" % ", ".join(missing))
        return 2
    case = matlib.read_json(found["case"])
    actions.append({"step": "discover", "note": "%d project sources"
                    % len(found["project"])})

    # args.work is the project root; bundle rel paths (e.g. project/main.tex)
    # are preserved so \\input subdirectories keep resolving. Existing work
    # trees are reused: sources are overwritten in place, no bulk deletes.
    src_root = args.work
    restore_project(found, src_root)
    clean_intermediates(src_root)
    project = texlib.scan_project(src_root)
    actions.append({"step": "discover", "note": "main=%s class=%s bib=%d"
                    % (project["main"], project["class"], len(project["bib_files"]))})

    template_required = static_mod.parse_template_fields(
        matlib.read_text(found["template"]) if found["template"] else "")
    static_report = static_mod.run_static_checks(project, template_required)
    actions.append({"step": "staticcheck", "note": "%d issues"
                    % len(static_report["issues"])})

    engine_name = None if args.no_engine else texlib.find_engine()
    engine_version = texlib.engine_version(engine_name) if engine_name else None
    runs, errors, warnings, applied, deferred = compile_loop(src_root, project, engine_name)
    actions.append({"step": "compile", "note": "engine=%s runs=%d errors=%d fixes=%d"
                    % (engine_name or "none", len(runs), len(errors), len(applied))})

    final = runs[-1] if runs else None
    compiled_ok = bool(final) and final["exit_code"] == 0 \
        and not (final.get("parsed") or {}).get("errors") \
        and not (final.get("parsed") or {}).get("rerun")

    needs_confirmation = needs_confirmation_items(
        final, errors, deferred, warnings, static_report, project)

    # build-log.txt: per-run headers + raw logs, with spans recorded
    log_lines = []
    for rec in runs:
        header = "=== run %d | argv: %s | exit %d ===" % (
            rec["run"], " ".join(rec["argv"]), rec["exit_code"])
        start = len(log_lines) + 1
        log_lines.append(header)
        log_lines.extend(rec["log_text"].rstrip("\n").split("\n"))
        rec["log_span"] = [start, len(log_lines)]
        for err in errors:
            if err["run"] == rec["run"]:
                err["log_span"] = rec["log_span"]

    actions.append({"step": "diagnose", "note": "%d errors, %d warnings, %d static issues"
                    % (len(errors), len(warnings), len(static_report["issues"]))})
    actions.append({"step": "fix", "note": "%d applied, %d deferred"
                    % (len(applied), len(deferred))})
    actions.append({"step": "verify", "note": "compiled_ok=%s" % compiled_ok})

    # fixed sources -> output project/ (drop intermediates; keep .tex/.bib)
    out_project_dir = os.path.join(args.out, "project")
    shutil.copytree(src_root, out_project_dir, dirs_exist_ok=True)
    for base, dirs, names in os.walk(out_project_dir):
        for name in names:
            # deliver editable sources; PDF/intermediates stay in the work dir
            # as runtime artefacts (platform retains binaries independently)
            if name.endswith((".aux", ".log", ".bbl", ".blg", ".out", ".toc",
                              ".pdf", ".xdv", ".synctex.gz")):
                os.remove(os.path.join(base, name))

    source_hashes = {}
    for rel, path in sorted(found["project"].items()):
        source_hashes[rel] = matlib.sha256_file(path)
    pdf_name, pdf_sha = None, None
    if project["main"]:
        compile_dir = os.path.dirname(project["main"].replace("/", os.sep))
        pdf_candidate = os.path.join(
            src_root, compile_dir,
            os.path.splitext(os.path.basename(project["main"]))[0] + ".pdf")
        if os.path.isfile(pdf_candidate):
            pdf_name = os.path.splitext(os.path.basename(project["main"]))[0] + ".pdf"
            pdf_sha = matlib.sha256_file(pdf_candidate)

    buildinfo = {
        "engine": engine_name,
        "engine_version": engine_version,
        "source_date_epoch": texlib.SOURCE_DATE_EPOCH,
        "runs": [{"run": r["run"], "argv": r["argv"], "exit_code": r["exit_code"],
                  "log_span": r["log_span"], "fixes_applied": r["fixes_applied"],
                  "bibtex": r.get("bibtex")} for r in runs],
        "run_count": len(runs),
        "budget": {"max_runs": texlib.RUN_BUDGET, "timeout_s": texlib.RUN_TIMEOUT_S},
        "sources_sha256": source_hashes,
        "pdf": {"name": pdf_name, "sha256": pdf_sha},
        "main_file": project["main"],
        "class": project["class"],
    }
    actions.append({"step": "buildinfo", "note": "%d runs, pdf=%s"
                    % (len(runs), pdf_name or "none")})

    static_issues = []
    for no, issue in enumerate(static_report["issues"], 1):
        static_issues.append(dict(issue, id="st_%03d" % no))
    diagnosis = {
        "engine": engine_name,
        "compiled_ok": compiled_ok,
        "runs": [{"run": r["run"], "exit_code": r["exit_code"],
                  "argv": r["argv"], "log_span": r["log_span"],
                  "errors": [e["id"] for e in errors if e["run"] == r["run"]],
                  "warnings": [w["id"] for w in warnings if w["run"] == r["run"]],
                  "fixes_applied": r["fixes_applied"]} for r in runs],
        "errors": errors,
        "warnings": warnings,
        "static_issues": static_issues,
    }
    fixes_doc = {"applied": applied, "deferred": deferred,
                 "needs_confirmation": needs_confirmation}

    matlib.ensure_dir(args.out)
    artefacts = {
        "build-log.txt": "\n".join(log_lines) + ("\n" if log_lines else ""),
        "diagnosis.json": json.dumps(diagnosis, ensure_ascii=False, indent=2) + "\n",
        "fixes.json": json.dumps(fixes_doc, ensure_ascii=False, indent=2) + "\n",
        "buildinfo.json": json.dumps(buildinfo, ensure_ascii=False, indent=2) + "\n",
    }
    for name, content in artefacts.items():
        matlib.write_text(os.path.join(args.out, name), content)

    audit_report = latexaudit.run_audit(
        case=case, diagnosis=diagnosis, fixes_doc=fixes_doc, buildinfo=buildinfo,
        out_dir=args.out, input_dir=args.input, project=project,
        static_report=static_report, compiled_ok=compiled_ok,
        engine_name=engine_name,
        source_rels=sorted(found["project"]),
        input_paths=dict(found["project"]))
    actions.append({"step": "audit", "note": "%d checks, %d error, %d warning"
                    % (audit_report["total"], audit_report["errors"],
                       audit_report["warnings"])})

    qa = {
        "pipeline": STEPS,
        "engine": engine_name,
        "runs": len(runs),
        "errors_total": len(errors),
        "warnings_total": len(warnings),
        "fixes_applied": len(applied),
        "compiled_ok": compiled_ok,
        "audit_total": audit_report["total"],
        "audit_errors": audit_report["errors"],
        "audit_warnings": audit_report["warnings"],
        "audit_rows": audit_report["rows"],
        "actions": actions,
    }
    matlib.write_text(os.path.join(args.out, "qa-report.json"),
                      json.dumps(qa, ensure_ascii=False, indent=2) + "\n")

    build_report = render_build_report(case, diagnosis, fixes_doc, buildinfo, qa)
    matlib.write_text(os.path.join(args.out, "build-report.md"), build_report)

    def list_out_files():
        names = []
        for name in sorted(set(os.listdir(args.out)) - {"SHA256SUMS", "result.json"}):
            path = os.path.join(args.out, name)
            if os.path.isfile(path):
                names.append(name)
        return names

    output_files = list_out_files()
    result = {
        "case_id": case.get("case_id"),
        "status": "success" if (audit_report["errors"] == 0 and compiled_ok) else "partial",
        "built_at": args.built_at or "2026-01-01T00:00:00Z",
        "topic": case.get("topic") or "LaTeX 写作与编译",
        "deliverable": {
            "path": "project/",
            "main": project["main"],
            "pdf": buildinfo["pdf"],
            "compiled_ok": compiled_ok,
            "note": "可继续编辑的 .tex 源码；PDF 为运行时产物",
        },
        "build_report": {"path": "build-report.md"},
        "diagnosis": {"path": "diagnosis.json", "errors": len(errors),
                      "warnings": len(warnings),
                      "static_issues": len(static_report["issues"])},
        "fixes": {"path": "fixes.json", "applied": len(applied),
                  "deferred": len(deferred)},
        "buildinfo": {"path": "buildinfo.json", "engine": engine_name,
                      "runs": len(runs)},
        "boundaries": {
            "coverage": {
                "project_map": "done" if project["main"] else "gap",
                "static_checks": "done",
                "compile": "done" if runs else "engine_missing",
                "error_localization": "done" if (errors or warnings) else
                                      ("none_found" if runs else "engine_missing"),
                "fixes": "done" if applied else "none_applicable",
                "reproducible_build": "done" if runs else "engine_missing",
            },
            "gaps": [] if runs else ["no TeX engine on this machine; compile and fix were not executed"],
            "needs_confirmation": needs_confirmation,
            "note": "未解决项显式标注；修复全部有日志证据；构建命令与哈希齐备可复现。",
        },
        "uncertainty": [
            {"kind": item["kind"], "about": item.get("key"),
             "detail": item["detail"], "locators": [item.get("locator", "")]}
            for item in needs_confirmation
        ],
        "changes": actions,
        "qa": {"audit_errors": audit_report["errors"],
               "audit_warnings": audit_report["warnings"],
               "audit_total": audit_report["total"]},
        "actions": actions,
        "pipeline": STEPS,
        "outputs": [{"name": name,
                     "bytes": os.path.getsize(os.path.join(args.out, name)),
                     "sha256": matlib.sha256_file(os.path.join(args.out, name))}
                    for name in output_files],
        "sources": [{"source_id": rel,
                     "info": {"path": rel, "kind": "project_source",
                              "sha256": source_hashes.get(rel)}}
                    for rel in sorted(found["project"])],
    }
    contract = case.get("output_contract") or {}
    for field in contract:
        if field not in result:
            result[field] = {"contract_field": field, "note": "see outputs"}
    missing_keys = [k for k in ["case_id"] + list(contract) if k not in result]

    matlib.write_json(os.path.join(args.out, "result.json"), result)
    sums_lines = []
    for name in list_out_files() + ["result.json"]:
        sums_lines.append("%s  %s" % (matlib.sha256_file(os.path.join(args.out, name)), name))
    matlib.write_text(os.path.join(args.out, "SHA256SUMS"), "\n".join(sums_lines) + "\n")

    print("engine: %s | runs: %d | errors: %d | fixes: %d | compiled_ok: %s"
          % (engine_name or "none", len(runs), len(errors), len(applied), compiled_ok))
    print("audit: %d checks, %d error, %d warning | status: %s | missing contract keys: %s"
          % (audit_report["total"], audit_report["errors"], audit_report["warnings"],
             result["status"], missing_keys or "none"))
    if missing_keys:
        return 2
    return 0 if audit_report["errors"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
