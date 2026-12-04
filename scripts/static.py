"""Static checks: environment pairing, label/cite integrity, template fields.

These run before any compilation and catch the structural errors that a log
would only surface indirectly. Every issue carries a file@line locator so
the report can be replayed against the source.
"""

import re

from texlib import strip_comments

BEGIN_RE = re.compile(r"^\s*\\begin\{(?P<env>[A-Za-z*]+)\}")
END_RE = re.compile(r"^\s*\\end\{(?P<env>[A-Za-z*]+)\}")
LABEL_RE = re.compile(r"\\label\{(?P<key>[^}]+)\}")
REF_RE = re.compile(r"\\(?:ref|eqref|autoref|pageref|cref|Cref|cpageref)\{(?P<keys>[^}]+)\}")
CITE_RE = re.compile(r"\\(?:cite|citep|citet|citealp|citeauthor|citeyear|parencite|textcite|autocite)\*?(?P<opt>\[[^\]]*\])?\{(?P<keys>[^}]+)\}")
BIBENTRY_RE = re.compile(r"^@\w+\{\s*(?P<key>[^,\s]+)\s*,", re.M)
PACKAGE_RE = re.compile(r"^\s*\\usepackage(?P<opt>\[[^\]]*\])?\{(?P<names>[^}]+)\}", re.M)
FIELD_RE = re.compile(r"^\s*\\(?P<name>title|author|keywords|institute|affiliation|date)\s*[\[{]", re.M)


def _locator(path, line_no):
    return "%s@%d-%d" % (path, line_no, line_no)


def check_environments(path, body):
    """Unmatched \\begin/\\end pairs inside one file (comment-aware)."""
    issues, stack = [], []
    for no, line in enumerate(strip_comments(body).split("\n"), 1):
        for m in BEGIN_RE.finditer(line):
            stack.append((m.group("env"), no))
        for m in END_RE.finditer(line):
            env = m.group("env")
            if stack and stack[-1][0] == env:
                stack.pop()
            elif env in [e for e, _ in stack]:
                # out-of-order close: report both
                idx = [e for e, _ in stack].index(env)
                bad = stack[idx]
                issues.append({
                    "kind": "env_mismatch", "file": path, "line": no,
                    "locator": _locator(path, no),
                    "detail": "\\end{%s} closes out of order; \\begin{%s} at line %d is still open"
                              % (env, stack[-1][0], stack[-1][1]),
                })
                stack = stack[:idx]
            else:
                issues.append({
                    "kind": "env_mismatch", "file": path, "line": no,
                    "locator": _locator(path, no),
                    "detail": "\\end{%s} without matching \\begin{%s}" % (env, env),
                })
    for env, no in stack:
        issues.append({
            "kind": "env_mismatch", "file": path, "line": no,
            "locator": _locator(path, no),
            "detail": "\\begin{%s} opened at line %d is never closed" % (env, no),
        })
    return issues


def check_refs(project):
    """\\ref/\\eqref/\\cref targets must exist as \\label definitions."""
    labels, refs = {}, []
    for path in project["files"]:
        body = project["contents"][path]
        if not path.lower().endswith(".tex"):
            continue
        for m in LABEL_RE.finditer(strip_comments(body)):
            line_no = body[:m.start()].count("\n") + 1
            labels.setdefault(m.group("key"), []).append(_locator(path, line_no))
        for m in REF_RE.finditer(strip_comments(body)):
            line_no = body[:m.start()].count("\n") + 1
            for key in m.group("keys").split(","):
                refs.append((key.strip(), path, line_no))
    issues = []
    for key, path, line_no in refs:
        if key and key not in labels:
            issues.append({
                "kind": "undefined_ref", "file": path, "line": line_no,
                "locator": _locator(path, line_no),
                "detail": "refers to label `%s` which is never defined" % key,
            })
    return issues, labels


def check_cites(project):
    """\\cite keys must exist in the project .bib files."""
    bib_keys = {}
    for path in project["bib_files"]:
        for m in BIBENTRY_RE.finditer(project["contents"].get(path, "")):
            bib_keys.setdefault(m.group("key"), _locator(path, project["contents"][path][:m.start()].count("\n") + 1))
    cited = []
    for path in project["files"]:
        body = project["contents"][path]
        if not path.lower().endswith(".tex"):
            continue
        for m in CITE_RE.finditer(strip_comments(body)):
            line_no = body[:m.start()].count("\n") + 1
            for key in m.group("keys").split(","):
                cited.append((key.strip(), path, line_no))
    issues = []
    for key, path, line_no in cited:
        if key and key not in bib_keys:
            issues.append({
                "kind": "missing_bib_entry", "file": path, "line": line_no,
                "locator": _locator(path, line_no),
                "detail": "cites `%s` which has no .bib entry (needs the author, not a fix)" % key,
            })
    unused = sorted(set(bib_keys) - {k for k, _, _ in cited})
    return issues, cited, unused


def parse_template_fields(notes_text):
    """Extract required \\field names from template notes.

    Lines like `- 必填 \\keywords{...}` or `- required \\title{...}` yield
    the control sequence token.
    """
    required = []
    for line in (notes_text or "").split("\n"):
        if not re.search(r"必填|required|必须|mandatory", line, re.I):
            continue
        for m in re.finditer(r"\\([A-Za-z]+)\s*[\[{]", line):
            name = m.group(1)
            if name not in required:
                required.append(name)
    return required


def check_template_fields(required, project):
    """Each required field must appear in a .tex source of the project."""
    present = set()
    for path in project["files"]:
        if not path.lower().endswith(".tex"):
            continue
        for m in FIELD_RE.finditer(project["contents"][path]):
            present.add(m.group("name"))
    issues = []
    for name in required:
        if name not in present:
            issues.append({
                "kind": "template_field_missing", "file": project["main"] or "?",
                "line": None, "locator": "%s@?" % (project["main"] or "?"),
                "detail": "template requires \\%s but it is absent from every source; "
                          "needs the author's real content" % name,
            })
    return issues, sorted(present)


def check_document_shell(project):
    """\\documentclass and the document body must exist in the main file."""
    issues = []
    main = project["main"]
    if not main:
        issues.append({
            "kind": "no_main_file", "file": "?", "line": None, "locator": "?@?",
            "detail": "no .tex source with \\documentclass found",
        })
        return issues
    body = project["contents"][main]
    if "\\begin{document}" not in body or "\\end{document}" not in body:
        line_no = 1
        issues.append({
            "kind": "shell_incomplete", "file": main, "line": line_no,
            "locator": _locator(main, line_no),
            "detail": "main file lacks \\begin{document}/\\end{document}",
        })
    return issues


def run_static_checks(project, template_required):
    issues = []
    for path in project["files"]:
        if path.lower().endswith(".tex"):
            issues.extend(check_environments(path, project["contents"][path]))
    ref_issues, labels = check_refs(project)
    cite_issues, cited, unused = check_cites(project)
    issues.extend(ref_issues)
    issues.extend(cite_issues)
    issues.extend(check_document_shell(project))
    template_issues, present = check_template_fields(template_required, project)
    issues.extend(template_issues)
    # packages already loaded (for the fixer to know the preamble state)
    loaded = []
    for path in project["files"]:
        if path.lower().endswith(".tex"):
            for m in PACKAGE_RE.finditer(project["contents"][path]):
                for name in m.group("names").split(","):
                    loaded.append(name.strip())
    return {
        "issues": issues,
        "labels": labels,
        "cited": cited,
        "unused_bib_keys": unused,
        "template_required": template_required,
        "template_present": present,
        "packages_loaded": loaded,
    }
