"""TeX engine and project helpers for the LaTeX build-doctor pipeline.

Stdlib-only and deterministic. The compile layer tries engines in a fixed
order (latexmk -> pdflatex -> xelatex -> lualatex -> tectonic), records the
exact argv of every run, and pins SOURCE_DATE_EPOCH so PDFs carry a fixed
creation date. When no engine exists the pipeline degrades to static-only
diagnosis with an honest status instead of pretending a build happened.
"""

import os
import re
import shutil
import subprocess

# fixed epoch: 2000-01-01T00:00:00Z, honoured by TeX Live >= 2016 and tectonic
SOURCE_DATE_EPOCH = "946684800"

ENGINE_CANDIDATES = ["latexmk", "pdflatex", "xelatex", "lualatex", "tectonic"]
RUN_BUDGET = 6          # max engine invocations (900 s platform budget guard)
RUN_TIMEOUT_S = 150     # per-invocation cap

TEX_EXTS = (".tex", ".bib", ".cls", ".sty", ".dtx", ".ins")
TEXT_EXTS = (".md", ".txt", ".json", ".yaml", ".yml", ".csv")


def strip_bundle_suffix(name):
    """Bundle whitelist only allows text extensions, so project sources ship
    as main.tex.txt / refs.bib.txt. The runtime name drops the .txt."""
    if name.lower().endswith(".txt"):
        stem = name[:-4]
        for ext in TEX_EXTS:
            if stem.lower().endswith(ext):
                return stem
        return stem
    return name


def read_text(path):
    with open(path, "r", encoding="utf-8-sig", errors="replace") as handle:
        return handle.read()


def find_engine():
    """Return the first available engine name, or None."""
    for engine in ENGINE_CANDIDATES:
        if shutil.which(engine):
            return engine
    return None


def engine_version(engine):
    """Best-effort version string; '?' when it cannot be read."""
    if not engine:
        return "?"
    flags = {"tectonic": ["--version"], "latexmk": ["--version"],
             "pdflatex": ["--version"], "xelatex": ["--version"],
             "lualatex": ["--version"]}
    try:
        done = subprocess.run([engine] + flags[engine], capture_output=True,
                              text=True, timeout=60)
        out = (done.stdout or "") + (done.stderr or "")
        first = out.strip().splitlines()[0].strip() if out.strip() else "?"
        return first[:120]
    except Exception:
        return "?"


def engine_argv(engine, main_tex, workdir):
    """Exact command for one compile run, relative to workdir."""
    base = os.path.basename(main_tex)
    if engine == "latexmk":
        return ["latexmk", "-pdf", "-interaction=nonstopmode", "-f", base]
    if engine == "tectonic":
        return ["tectonic", "--keep-logs", "--keep-intermediates", base]
    # plain engines: pdflatex / xelatex / lualatex
    return [engine, "-interaction=nonstopmode", base]


def run_engine(engine, main_tex, workdir):
    """One compile invocation. Returns a record with argv, exit code and the
    path of the captured log text (engine .log or captured stdout/stderr)."""
    argv = engine_argv(engine, main_tex, workdir)
    env = dict(os.environ)
    env["SOURCE_DATE_EPOCH"] = SOURCE_DATE_EPOCH
    env["LC_ALL"] = "C"
    try:
        done = subprocess.run(argv, cwd=workdir, capture_output=True,
                              text=True, timeout=RUN_TIMEOUT_S, env=env)
        exit_code, out, err = done.returncode, done.stdout or "", done.stderr or ""
        timed_out = False
    except subprocess.TimeoutExpired as exc:
        exit_code, out, err, timed_out = 124, (exc.stdout or b"").decode("utf-8", "replace"), "timeout", True
    except OSError as exc:
        exit_code, out, err, timed_out = 127, "", str(exc), False

    log_path = os.path.join(workdir, os.path.splitext(os.path.basename(main_tex))[0] + ".log")
    log_text = ""
    if os.path.isfile(log_path):
        log_text = read_text(log_path)
    if not log_text:
        log_text = out + "\n" + err
    return {
        "argv": argv,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "log_path": log_path if os.path.isfile(log_path) else None,
        "log_text": log_text,
        "stdout": out,
    }


def detect_bib_rerun(engine, project):
    """Whether plain engines need an explicit bibtex pass in the rounds."""
    return engine in ("pdflatex", "xelatex", "lualatex") and project["bib_files"]


# --------------------------------------------------------------- log parsing

# "Overfull \hbox (12.34pt too wide) in paragraph at lines 34--38"
OVERFULL_RE = re.compile(r"Overfull \\hbox \((\d+(?:\.\d+)?)pt too wide\) in (?:paragraph|alignment) at lines (\d+)--(\d+)")
# "LaTeX Warning: Reference `sec:foo' on page 1 undefined on input line 12."
REF_UNDEF_RE = re.compile(r"LaTeX Warning: (Reference|Citation) [`']([^`']+)['`] on page \d+ undefined on input line (\d+)\.")
# "LaTeX Warning: There were undefined references."
ANY_UNDEF_RE = re.compile(r"LaTeX Warning: There were undefined references")
# only label churn is fixable by rerunning; persistent undefined citations are
# an author decision, so they must not keep the loop spinning
RERUN_RE = re.compile(r"LaTeX Warning: (?:Label\(s\) may have changed\. Rerun|References have changed\. Rerun)")
ERROR_RE = re.compile(r"^! (.*)$", re.M)


def strip_comments(text):
    """Remove % comments (keeping \\%) so static scans skip remarks."""
    out = []
    for line in text.split("\n"):
        kept, i = [], 0
        while i < len(line):
            ch = line[i]
            if ch == "\\" and i + 1 < len(line):
                kept.append(line[i:i + 2])
                i += 2
                continue
            if ch == "%":
                break
            kept.append(ch)
            i += 1
        out.append("".join(kept))
    return "\n".join(out)


def classify_error(message):
    """Map a TeX error message to a root-cause class."""
    low = message.lower()
    if "file `" in low or "file '" in low or ".sty' not found" in low or ".cls' not found" in low:
        if ".sty" in low:
            return "missing_package"
        if ".cls" in low:
            return "missing_class"
        return "missing_file"
    if "undefined control sequence" in low:
        return "undefined_command"
    if "environment" in low and ("undefined" in low or "no matching" in low):
        return "env_mismatch"
    if "missing $" in low or "math mode" in low or "display math" in low:
        return "math_mode"
    if "not found" in low:
        return "missing_file"
    if "emergency stop" in low:
        return "fatal_stop"
    return "other"


def parse_errors(log_text):
    """Parse classic TeX error blocks: `! message` + optional `l.NN context`.

    Returns a list of dicts with message, src_line (int or None) and the raw
    context snippet used for file attribution.
    """
    errors = []
    lines = log_text.split("\n")
    i = 0
    while i < len(lines):
        m = ERROR_RE.match(lines[i])
        if not m:
            i += 1
            continue
        message = m.group(1).strip()
        src_line, context = None, ""
        j = i + 1
        while j < len(lines) and j <= i + 8:
            lm = re.match(r"^l\.(\d+)\s?(.*)$", lines[j])
            if lm:
                src_line = int(lm.group(1))
                context = lm.group(2).strip()
                break
            if ERROR_RE.match(lines[j]):
                break
            j += 1
        errors.append({"message": message, "src_line": src_line, "context": context})
        i = j if j > i else i + 1
    return errors


def attribute_file(error, project_files, contents):
    """Pin an error to a project file.

    Strategy 1: missing-artefact errors name the missing path. Strategy 2:
    the `l.NN` context snippet is matched (exact, then prefix) against the
    project sources — TeX prints the offending line up to the error point.
    Fallback: the main file.
    """
    message = error["message"]
    fm = re.search(r"[`'\"]([^`'\"']+)\.(sty|cls|tex|bib) [`']?not found", message) \
        or re.search(r"File [`']([^`']+)['`] not found", message)
    if fm:
        return fm.group(1) + "." + fm.group(2)
    context = (error.get("context") or "").strip()
    if context and error.get("src_line"):
        exact, prefix = [], []
        for path in project_files:
            body_lines = contents.get(path, "").split("\n")
            if error["src_line"] <= len(body_lines):
                candidate = body_lines[error["src_line"] - 1].strip()
                if candidate == context:
                    exact.append(path)
                elif candidate.startswith(context):
                    prefix.append(path)
        if len(exact) == 1:
            return exact[0]
        if len(prefix) == 1:
            return prefix[0]
    return project_files[0] if project_files else "?"


def parse_log(log_text, project_files, contents):
    """Full diagnosis of one run's log: errors, undefined refs, boxes, rerun."""
    result = {
        "errors": [],
        "undefined_refs": [],
        "overfull": [],
        "rerun": bool(RERUN_RE.search(log_text)),
        "any_undefined_banner": bool(ANY_UNDEF_RE.search(log_text)),
    }
    for err in parse_errors(log_text):
        path = attribute_file(err, project_files, contents)
        result["errors"].append({
            "message": err["message"],
            "class": classify_error(err["message"]),
            "file": path,
            "line": err.get("src_line"),
            "context": err.get("context", ""),
        })
    for m in REF_UNDEF_RE.finditer(log_text):
        result["undefined_refs"].append({
            "kind": m.group(1).lower(), "key": m.group(2), "line": int(m.group(3)),
        })
    for m in OVERFULL_RE.finditer(log_text):
        result["overfull"].append({
            "badness_pt": float(m.group(1)), "line_start": int(m.group(2)),
            "line_end": int(m.group(3)),
        })
    return result


def dedupe_cascade(entries):
    """Mark errors after the first one in the same run as possible cascades."""
    out, seen_primary = [], False
    for entry in entries:
        entry = dict(entry)
        entry["primary"] = not seen_primary
        if entry["class"] != "fatal_stop":
            seen_primary = True
        out.append(entry)
    return out


# ------------------------------------------------------------- project model

DOCCLASS_RE = re.compile(r"^\s*\\documentclass(?P<opt>\[[^\]]*\])?\{(?P<cls>[^}]+)\}", re.M)
INPUT_RE = re.compile(r"\\(?:input|include)\{(?P<name>[^}]+)\}")
BIB_RE = re.compile(r"\\(?:bibliography|addbibresource)\{(?P<names>[^}]+)\}")


def refresh_contents(workdir, project):
    """Re-read project sources from the work dir (after fixes were applied)."""
    contents = {}
    for rel in project["files"]:
        path = os.path.join(workdir, rel.replace("/", os.sep))
        if os.path.isfile(path):
            contents[rel] = read_text(path)
    project["contents"] = contents
    return contents


def scan_project(src_dir):
    """Map a LaTeX project: main file, inputs, bib files, class/style files."""
    files = {}
    for base, dirs, names in os.walk(src_dir):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in sorted(names):
            path = os.path.join(base, name)
            rel = os.path.relpath(path, src_dir).replace("\\", "/")
            rel = strip_bundle_suffix(rel)
            if rel.lower().endswith(TEX_EXTS):
                files[rel] = read_text(path)
    mains = [p for p, body in files.items()
             if p.lower().endswith(".tex") and DOCCLASS_RE.search(body)]
    if not mains:
        mains = [p for p in files if p.lower().endswith(".tex")]
    main_file = sorted(mains, key=len)[0] if mains else None
    all_text = "\n".join(files.values())
    bib_files = []
    if main_file:
        for m in BIB_RE.finditer(files.get(main_file, "")):
            for name in m.group("names").split(","):
                name = name.strip()
                if not name:
                    continue
                for cand in (name if name.endswith(".bib") else name + ".bib",):
                    if cand in files:
                        bib_files.append(cand)
    # also catch bib files present but unreferenced
    for path in files:
        if path.lower().endswith(".bib") and path not in bib_files:
            bib_files.append(path)
    inputs = set()
    for path, body in files.items():
        if path.lower().endswith(".tex"):
            for m in INPUT_RE.finditer(body):
                stem = m.group("name").strip()
                for cand in (stem + ".tex", stem):
                    if cand in files:
                        inputs.add(cand)
    return {
        "files": sorted(files),
        "contents": files,
        "main": main_file,
        "bib_files": sorted(set(bib_files)),
        "inputs": sorted(inputs),
        "class": DOCCLASS_RE.search(all_text).group("cls") if DOCCLASS_RE.search(all_text) else None,
    }
