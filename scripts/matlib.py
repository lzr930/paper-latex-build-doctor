"""Shared helpers for the methods-and-experiments pipeline.

Everything here is deterministic: same input, same bytes out. No clock reads, no
hash randomisation, no locale-dependent formatting. The pipeline is stdlib-only
on purpose, so a reviewer can run it in a bare python image.

Two helpers matter most for this task. `locator` pairs a material file with a
1-based line range so every extracted element can be traced back; `resolve_locator`
re-opens the file and returns the exact lines, which is how the audit proves that
a quoted value really exists in the material.
"""

import hashlib
import json
import os
import re
import unicodedata

# --------------------------------------------------------------------------- io


def read_text(path):
    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        return handle.read()


def write_text(path, text):
    parent = os.path.dirname(path)
    if parent:
        ensure_dir(parent)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def read_json(path):
    with open(path, "r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def write_json(path, obj):
    write_text(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def ensure_dir(path):
    if path and not os.path.isdir(path):
        os.makedirs(path)


def sha256_bytes(raw):
    return hashlib.sha256(raw).hexdigest()


def sha256_file(path):
    with open(path, "rb") as handle:
        return sha256_bytes(handle.read())


def sha256_text(text):
    return sha256_bytes(text.encode("utf-8"))


def short_id(prefix, *parts):
    """Content-addressed id: stable across runs, independent of ordering."""
    seed = "\x1f".join(str(p) for p in parts)
    return "%s_%s" % (prefix, sha256_text(seed)[:10])


# ------------------------------------------------------------------------ text

DASHES = "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"
QUOTES = {
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'",
    "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"',
    "\u00ab": '"', "\u00bb": '"',
}


def fold(text):
    """Casefold, strip accents, unify dashes/quotes, collapse whitespace."""
    if text is None:
        return ""
    out = unicodedata.normalize("NFKD", str(text))
    out = "".join(ch for ch in out if not unicodedata.combining(ch))
    for ch in DASHES:
        out = out.replace(ch, "-")
    for src, dst in QUOTES.items():
        out = out.replace(src, dst)
    out = out.replace("\u00a0", " ").replace("\u2009", " ").replace("\u202f", " ")
    out = re.sub(r"\s+", " ", out)
    return out.strip().casefold()


def squash(text):
    """Fold plus: keep only letters and digits. Used for containment checks."""
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", fold(text))


def norm_title(text):
    """Title key for duplicate detection: folded, punctuation-free, no leading
    article, no trailing subtitle punctuation."""
    out = fold(text)
    out = re.sub(r"^(the|a|an)\s+", "", out)
    out = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", " ", out)
    return re.sub(r"\s+", " ", out).strip()


def token_list(text):
    return [t for t in re.split(r"[^0-9a-zA-Z\u4e00-\u9fff]+", fold(text)) if t]


STOPWORDS = set("""
a an the and or but if then than that this these those such of in on at to for from by with
without within into onto over under between among during after before as is are was were be been
being it its their there here we our you your they them he she his her not no nor so very more most
much many some any each both either neither other another same own only also just can could may
might must shall should will would do does did done have has had having about against because
while where when which who whom whose what how why all one two three study studies paper article
results result method methods show shows shown using used use based however thus therefore
""".split())


def content_tokens(text, min_len=3):
    return [t for t in token_list(text) if len(t) >= min_len and t not in STOPWORDS]


def jaccard(left, right):
    a, b = set(left), set(right)
    if not a or not b:
        return 0.0
    return len(a & b) / float(len(a | b))


def coverage(needle, haystack):
    """Fraction of `needle` tokens present in `haystack`."""
    a = set(needle)
    if not a:
        return 0.0
    return len(a & set(haystack)) / float(len(a))


# ----------------------------------------------------------- sentence spans

# Abbreviations that end with a period but do not end a sentence. Compared after
# folding, so "Fig." and "fig." both hit.
ABBREV = set("""
al e.g i.e cf vs etc fig figs figg tab tabl table eq eqs ref refs no nos vol vols p pp
approx ca resp dr prof mr mrs ms jr sr inc ltd co corp dept univ assoc soc rev ed eds
suppl resp min max avg sd se sem ci ns wt% at% mol% vol% ca chap sec secs art
""".split())

# Taxa abbreviations: "Chlorella sp." is a name, not a sentence end. Only treated
# as an abbreviation when the next word starts uppercase (a species epithet).
TAXON_ABBREV = {"sp", "spp", "subsp", "var", "cv"}


def _is_abbrev(token):
    core = token.strip("([{\"'").rstrip(")").casefold()
    if not core:
        return False
    core = core.rstrip(".")
    if core in ABBREV:
        return True
    # single initial: "D", "J", "M"
    if len(core) == 1 and core.isalpha():
        return True
    # "D." style already covered; "Jr." covered; "A.B." covered by len<=2 letters
    if re.fullmatch(r"(?:[a-z]\.){1,3}[a-z]?", core):
        return True
    return False


def split_sentences(text):
    """Return [(start, end)] spans covering `text`, in order, non-overlapping.

    Trailing whitespace is excluded from a span so `text[start:end]` is the
    sentence itself.
    """
    spans = []
    if not text:
        return spans
    start = 0
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if ch not in ".!?":
            i += 1
            continue
        # consume closing quotes/brackets after the terminator
        j = i + 1
        while j < n and text[j] in "\"')]\u2019\u201d":
            j += 1
        if j >= n:
            spans.append((start, i + 1))
            start = n
            break
        if not text[j].isspace():
            i += 1
            continue
        # next non-space character
        k = j
        while k < n and text[k].isspace():
            k += 1
        if k >= n:
            spans.append((start, i + 1))
            start = n
            break
        nxt = text[k]
        prev_word = text[start:i].split()[-1] if text[start:i].split() else ""
        # decimal: 0.05
        if ch == "." and prev_word.endswith(tuple("0123456789")) and text[i - 1:i].isdigit() and nxt.isdigit():
            i += 1
            continue
        if ch == "." and _is_abbrev(prev_word):
            # "et al. (2020)" -> continuation; "Fig. 3" -> continuation
            i += 1
            continue
        if ch == "." and prev_word.rstrip(".").casefold() in TAXON_ABBREV and nxt.isupper():
            i += 1
            continue
        if nxt in "([{":
            # "…(Smith, 2020)" continues the sentence; also "…(1)" enumerations
            i += 1
            continue
        if nxt.islower():
            i += 1
            continue
        spans.append((start, i + 1))
        start = k
        i = k
    if start < n:
        tail = text[start:]
        if tail.strip():
            spans.append((start, n))
    # normalise: drop empty spans, trim trailing space
    out = []
    for s, e in spans:
        while e > s and text[e - 1].isspace():
            e -= 1
        if e > s and text[s:e].strip():
            out.append((s, e))
    return out


def sentence_at(spans, pos):
    """Index of the sentence containing character position `pos`."""
    for idx, (s, e) in enumerate(spans):
        if s <= pos < e:
            return idx
        if pos == e:
            return idx
    return len(spans) - 1 if spans else -1


TERMINAL = ".!?;:"


def clause_end(text, sentence_span, marker_pos_hint=None):
    """Position just before the terminal punctuation of a sentence."""
    s, e = sentence_span
    pos = e
    while pos > s and text[pos - 1] in "\"')]\u2019\u201d":
        pos -= 1
    while pos > s and text[pos - 1] in TERMINAL:
        pos -= 1
    return pos


# ------------------------------------------------------------------- locators


def make_locator(source_id, block_id, offset):
    return "%s/%s@%d-%d" % (source_id, block_id, offset[0], offset[1])


def parse_locator(locator):
    match = re.match(r"^(?P<source>[^/]+)/(?P<block>[^@]+)@(?P<start>\d+)-(?P<end>\d+)$", locator or "")
    if not match:
        return None
    return {
        "source_id": match.group("source"),
        "block_id": match.group("block"),
        "offset": [int(match.group("start")), int(match.group("end"))],
    }


# ------------------------------------------------------------------- counting


def fmt_pages(first, last):
    if not first:
        return ""
    if not last or last == first:
        return str(first)
    return "%s-%s" % (first, last)


def is_doi(value):
    return bool(re.match(r"^10\.\d{4,9}/\S+$", value or ""))


def natural_key(text):
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", text or "")]


def stable_sort(items, key):
    return sorted(items, key=lambda item: (natural_key(str(key(item))), str(key(item))))
