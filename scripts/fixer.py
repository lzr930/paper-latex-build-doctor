"""Evidence-driven safe fixes.

A fix is applied only when (a) a compile-log error names the root cause and
(b) the remedy is on a fixed whitelist (a known command -> package map or a
rename to an existing project file). Anything else — missing bib entries,
missing template fields, unknown commands — is deferred to
needs_confirmation instead of being invented. Every fix records before/after
lines and the error ids it answers, so the audit can replay it.
"""

import os
import re

from texlib import strip_comments

# control sequence -> package that provides it (log evidence: the undefined
# command in the error context). cleveref must load after hyperref.
COMMAND_PACKAGES = {
    "toprule": "booktabs", "midrule": "booktabs", "bottomrule": "booktabs",
    "addlinespace": "booktabs", "specialrule": "booktabs",
    "cref": "cleveref", "Cref": "cleveref", "cpageref": "cleveref",
    "mathbb": "amssymb", "mathfrak": "amssymb", "mathscr": "mathrsfs",
    "bm": "bm",
    "includegraphics": "graphicx",
    "multirow": "multirow",
    "lstinline": "listings", "lstinputlisting": "listings",
    "gls": "glossaries", "acrfull": "glossaries",
    "SI": "siunitx", "si": "siunitx", "num": "siunitx", "numrange": "siunitx",
}
ENV_PACKAGES = {
    "lstlisting": "listings",
    "algorithm": "algorithm",
    "algorithmic": "algpseudocode",
    "alignat": "amsmath",
    "cases": "amsmath",
    "subfigure": "subcaption",
}
# load-order constraints: package -> must load after this package
LOAD_AFTER = {"cleveref": "hyperref"}

PACKAGE_LINE_RE = re.compile(r"^\s*\\usepackage(?:\[[^\]]*\])?\{(?P<names>[^}]+)\}")
DOCCONTEXT_RE = re.compile(r"\\([A-Za-z]+)")


def command_from_error(entry):
    """The undefined control sequence from the log context line.

    TeX prints the line up to the error point, so the culprit is the LAST
    control sequence in the context (e.g. `\\mathcal{L} \\;=\\; \\mathbb`
    fails at \\mathbb, not \\mathcal).
    """
    last = None
    for m in DOCCONTEXT_RE.finditer(entry.get("context", "")):
        last = m.group(1)
    return last


def env_from_error(entry):
    m = re.search(r"[Ee]nvironment (\w+) undefined", entry["message"])
    return m.group(1) if m else None


def add_package_fix(lines, package):
    """Plan the insertion of \\usepackage{package} in the preamble.

    Returns (target_index, new_line) or None when the package is already
    loaded. Load-order constraints (cleveref after hyperref) are honoured.
    """
    new_line = "\\usepackage{%s}" % package
    insert_at, last_usepkg = None, None
    for no, line in enumerate(lines):
        if re.match(r"^\s*\\begin\{document\}", line):
            insert_at = no
            break
        m = PACKAGE_LINE_RE.match(line)
        if m:
            names = [n.strip() for n in m.group("names").split(",")]
            if package in names:
                return None
            last_usepkg = no
    required_after = LOAD_AFTER.get(package)
    if required_after:
        scan_end = insert_at if insert_at is not None else len(lines)
        for no, line in enumerate(lines[:scan_end]):
            names = PACKAGE_LINE_RE.match(line)
            if names and required_after in [n.strip() for n in names.group("names").split(",")]:
                last_usepkg = max(last_usepkg or 0, no)
    target = (last_usepkg + 1) if last_usepkg is not None else (insert_at or 0)
    indent = re.match(r"^\s*", lines[target]).group(0) if target < len(lines) else ""
    return target, indent + new_line + " % [build-doctor] added: package missing (compile-log evidence)"


def similar_file(name, files):
    """Unique case/punctuation-insensitive match for a missing file name."""
    stem = name.rsplit(".", 1)[0].lower()
    norm = re.sub(r"[^a-z0-9]", "", stem)
    hits = []
    for path in files:
        base = path.rsplit("/", 1)[-1]
        if re.sub(r"[^a-z0-9]", "", base.rsplit(".", 1)[0].lower()) == norm:
            hits.append(path)
    return hits[0] if len(hits) == 1 else None


def rename_fix(entry, project):
    """Missing file whose close relative exists in the project: fix the reference."""
    missing = entry["file"]
    target = similar_file(missing, project["files"])
    if not target:
        return None
    stem = missing.rsplit(".", 1)[0]
    repl = target.rsplit(".", 1)[0]
    for path in project["files"]:
        if not path.lower().endswith(".tex"):
            continue
        body = project["contents"][path]
        for no, line in enumerate(body.split("\n"), 1):
            plain = strip_comments(line)
            if re.search(r"\\(?:input|include|bibliography|addbibresource)\{[^}]*%s" % re.escape(stem), plain):
                return {"file": path, "line": no, "before": line,
                        "after": line.replace(stem, repl), "target_file": target}
    return None


def plan_fixes(entries, project):
    """Turn log-evidenced primary errors into a fix plan: applied vs deferred."""
    plan = {"fixes": [], "deferred": []}
    for entry in entries:
        if not entry.get("primary"):
            continue  # cascades are answered by fixing the primary error
        if entry["class"] == "missing_package":
            pkg = re.search(r"[`'\"]([\w.-]+)\.sty", entry["message"])
            if pkg:
                plan["fixes"].append({"kind": "add_package", "package": pkg.group(1),
                                      "error_id": entry["id"], "entry": entry})
                continue
        if entry["class"] == "undefined_command":
            cmd = command_from_error(entry)
            pkg = COMMAND_PACKAGES.get(cmd)
            if pkg:
                plan["fixes"].append({"kind": "add_package", "package": pkg,
                                      "via_command": cmd, "error_id": entry["id"],
                                      "entry": entry})
                continue
        if entry["class"] in ("missing_file", "missing_class"):
            fix = rename_fix(entry, project)
            if fix:
                plan["fixes"].append({"kind": "rename_file", **fix,
                                      "error_id": entry["id"], "entry": entry})
                continue
        if entry["class"] == "env_mismatch":
            pkg = ENV_PACKAGES.get(env_from_error(entry))
            if pkg:
                plan["fixes"].append({"kind": "add_package", "package": pkg,
                                      "via_env": env_from_error(entry),
                                      "error_id": entry["id"], "entry": entry})
                continue
        plan["deferred"].append({
            "error_id": entry["id"],
            "reason": "root cause outside the safe-fix whitelist; needs the author",
            "entry": entry,
        })
    return plan


def apply_fixes(plan, workdir, project):
    """Apply the plan to the work copy of the sources.

    Returns applied records: {fix_id, kind, file, line, before, after,
    reason, evidence}. Files are modified in place inside the work copy;
    the original input is never touched.
    """
    applied = []
    for item in plan["fixes"]:
        if item["kind"] == "add_package":
            main = project["main"]
            if not main:
                continue
            path = os.path.join(workdir, main.replace("/", os.sep))
            with open(path, "r", encoding="utf-8") as handle:
                lines = handle.read().split("\n")
            planned = add_package_fix(lines, item["package"])
            if not planned:
                continue
            no, new_line = planned
            before = lines[no] if no < len(lines) else ""
            lines.insert(no, new_line)
            with open(path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write("\n".join(lines))
            via = item.get("via_command") or item.get("via_env") or item["package"]
            applied.append({
                "fix_id": "fix_%s_%02d" % (item["package"], len(applied) + 1),
                "kind": "add_package",
                "package": item["package"],
                "via_command": item.get("via_command"),
                "via_env": item.get("via_env"),
                "file": main, "line": no + 1,
                "before": before, "after": new_line,
                "reason": "log shows `%s` needs package %s" % (via, item["package"])
                          + (" (command undefined)" if item.get("via_command")
                             else " (environment undefined)" if item.get("via_env") else ""),
                "evidence": [item["error_id"]],
            })
        elif item["kind"] == "rename_file":
            path = os.path.join(workdir, item["file"].replace("/", os.sep))
            with open(path, "r", encoding="utf-8") as handle:
                lines = handle.read().split("\n")
            no = item["line"] - 1
            if 0 <= no < len(lines):
                before = lines[no]
                stem = item["before"].rsplit(".", 1)[0] if "." in item["before"] else item["before"]
                lines[no] = item["after"]
                with open(path, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write("\n".join(lines))
                applied.append({
                    "fix_id": "fix_rename_%02d" % (len(applied) + 1),
                    "kind": "rename_file",
                    "file": item["file"], "line": item["line"],
                    "before": before, "after": item["after"],
                    "reason": "missing file has a unique close match in the project: %s"
                              % item["target_file"],
                    "evidence": [item["error_id"]],
                })
    return applied
