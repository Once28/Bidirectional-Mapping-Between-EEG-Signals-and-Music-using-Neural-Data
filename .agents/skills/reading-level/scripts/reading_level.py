#!/usr/bin/env python3
"""Measure the reading level of public-facing text against a target grade the user sets. Read-only.

  reading_level.py page.md --target-grade 8
  reading_level.py site/ --target-grade 9 --max-sentence-words 20
  reading_level.py notice.html --target-grade 8 --jargon our-words.json --report reading.json

Reads .md, .markdown, .html, .htm and .txt files (a folder is searched for them). Markdown front matter, code
blocks, inline code, link targets, images and tables are left out; HTML script, style, pre and code
are left out. Headings are not scored for grade or sentence length but are checked for jargon.

What it checks, per file:
  document grade   Flesch-Kincaid grade of the whole text; FAIL when above --target-grade
  reading ease     Flesch reading ease, reported; FAIL when below --min-ease if that is given
  paragraphs       grade and ease of each paragraph of at least min_paragraph_words words;
                   FAIL when a paragraph is more than --paragraph-margin grades above the target
  long sentences   FAIL for each sentence over --max-sentence-words words
  jargon           FAIL for each word or phrase found from the jargon list (default: references/jargon.json,
                   a small example set; pass your own with --jargon, JSON or a .txt with "term = plainer" lines)
  passive voice    WARN for sentences that look passive (a rule of thumb: a form of "to be" or "get" before a
                   past participle); warnings never fail
Defaults for the limits come from references/thresholds.json; each is marked unverified there.

Scores use an English syllable rule of thumb, so they can differ by about a grade from other tools. The
formulas are for English only. A grade is a rough guide to difficulty, not proof the text is clear, and not a
finding about compliance with any plain-language law.

Exit codes: 0 = pass, 1 = fail (a grade above target, a long sentence, a jargon word, ease below --min-ease),
            2 = not verified (a file too short to score, unreadable or of an unsupported type)
                or blocked (no target grade, no path, no readable files, a bad jargon or thresholds file).
--report writes the findings as JSON to a NEW file; it refuses to overwrite. The last line printed is the result.
"""
import argparse
import html.parser
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
THRESHOLDS = HERE.parent / "references" / "thresholds.json"
JARGON = HERE.parent / "references" / "jargon.json"
TEXT_TYPES = {".md", ".markdown", ".html", ".htm", ".txt"}
SKIP_TYPES = {".docx", ".doc", ".pdf", ".odt", ".rtf", ".pages"}
ABBREV = {"e.g", "i.e", "etc", "mr", "mrs", "ms", "dr", "st", "no", "vs", "approx", "dept", "inc", "ltd", "jan",
          "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec", "fig", "p", "pp"}
WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9'’\-]*")
BE = r"(?:am|is|are|was|were|be|been|being|get|gets|got|gotten|getting)"
IRREGULAR = ("given taken made sent paid written done seen known shown told held kept brought bought thought "
             "found left lost built chosen driven eaten fallen forgotten frozen hidden spoken stolen sworn torn "
             "worn woven broken begun drawn grown thrown blown flown run set put cut shut hit let read led fed met "
             "sold sought caught taught understood withdrawn withheld forbidden undertaken overseen").split()
NOT_PARTICIPLE = {"need", "needed", "feed", "seed", "speed", "bed", "red", "shed", "hundred", "sacred", "naked",
                  "wicked", "open", "often", "even", "seven", "eleven", "children", "kitchen", "garden", "golden",
                  "happen", "listen", "chicken", "women", "men", "ten", "then", "when", "than", "been"}
PASSIVE = re.compile(r"\b" + BE + r"\s+(?:\w+ly\s+)?(\w+(?:ed|en)|" + "|".join(IRREGULAR) + r")\b", re.I)


def syllables(word):
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return 1 if re.search(r"\d", word) else 0
    if len(w) <= 3:
        return 1
    w = re.sub(r"(?:[^laeiouycghsxz]es|[^laeiouydt]ed|[^laeiouy]e)$", lambda m: m.group(0)[0], w)
    w = re.sub(r"^y", "", w)
    return max(1, len(re.findall(r"[aeiouy]{1,2}", w)))


def word_syllables(token):
    return sum(syllables(p) for p in token.split("-") if p) or 1


def split_sentences(text):
    """Split a paragraph into sentences on . ! ? followed by space or end, skipping common abbreviations."""
    out, start = [], 0
    for m in re.finditer(r"[.!?]+[\"')\]”’]*(?=\s|$)", text):
        before = text[start:m.start()].split()
        last = before[-1].lower().strip("(\"'") if before else ""
        if m.group(0).startswith(".") and (last in ABBREV or re.fullmatch(r"[a-z]", last)):
            continue
        piece = text[start:m.end()].strip()
        if piece:
            out.append(piece)
        start = m.end()
    rest = text[start:].strip()
    if rest:
        out.append(rest)
    return [s for s in out if WORD.search(s)]


class Para:
    def __init__(self, line, sentences, heading=False):
        self.line, self.sentences, self.heading = line, sentences, heading


def md_blocks(text):
    """Yield (line, [sentence strings], is_heading) for Markdown or plain text."""
    lines = text.splitlines()
    i = 0
    if lines and lines[0].strip() == "---":
        for j in range(1, len(lines)):
            if lines[j].strip() in ("---", "..."):
                i = j + 1
                break
    blocks, cur, cur_line, fence, items = [], [], 0, None, False

    def flush():
        nonlocal cur, items
        if cur:
            if items:
                sents = []
                for it in cur:
                    sents += split_sentences(it)
            else:
                sents = split_sentences(" ".join(cur))
            if sents:
                blocks.append(Para(cur_line, sents))
        cur, items = [], False

    for n in range(i, len(lines)):
        raw = lines[n]
        s = raw.strip()
        if fence:
            if s.startswith(fence):
                fence = None
            continue
        m = re.match(r"(`{3,}|~{3,})", s)
        if m:
            flush()
            fence = m.group(1)
            continue
        if not s or s.startswith("|") or re.fullmatch(r"[-*_=\s]{3,}", s) or raw.startswith("    ") and not cur:
            flush()
            continue
        if s.startswith("<!--"):
            flush()
            continue
        s = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", s)
        s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s)
        s = re.sub(r"`[^`]*`", "", s)
        s = re.sub(r"<[^>]+>", "", s)
        s = re.sub(r"[*_]{1,3}", "", s)
        h = re.match(r"#{1,6}\s+(.*)", s)
        if h:
            flush()
            blocks.append(Para(n + 1, [h.group(1)], heading=True))
            continue
        li = re.match(r"(?:[-*+]|\d+[.)])\s+(.*)", s)
        if li:
            if cur and not items:
                flush()
            if not cur:
                cur_line = n + 1
            items = True
            cur.append(li.group(1))
            continue
        s = re.sub(r"^>\s?", "", s)
        if not cur:
            cur_line = n + 1
        if items:
            cur[-1] += " " + s
        else:
            cur.append(s)
    flush()
    return blocks


class HTMLText(html.parser.HTMLParser):
    BLOCK = {"p", "li", "td", "th", "dd", "dt", "blockquote", "div", "section", "article", "main", "header",
             "footer", "aside", "figcaption", "caption", "summary", "br", "tr", "ul", "ol", "table", "form", "label"}
    HEAD = {"h1", "h2", "h3", "h4", "h5", "h6", "title"}
    SKIP = {"script", "style", "pre", "code", "noscript", "svg", "template"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks, self.buf, self.line, self.skip, self.head = [], [], 0, 0, False

    def flush(self):
        text = re.sub(r"\s+", " ", "".join(self.buf)).strip()
        if text:
            self.blocks.append(Para(self.line, [text] if self.head else split_sentences(text), heading=self.head))
        self.buf = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in self.BLOCK or tag in self.HEAD:
            self.flush()
            self.head = tag in self.HEAD
            self.line = self.getpos()[0]

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag in self.BLOCK or tag in self.HEAD:
            if tag == "li" and self.buf and not re.search(r"[.!?]\s*$", "".join(self.buf)):
                self.buf.append(".")
            self.flush()
            self.head = False

    def handle_data(self, data):
        if not self.skip:
            if not self.buf:
                self.line = self.getpos()[0]
            self.buf.append(data)


def html_blocks(text):
    p = HTMLText()
    p.feed(text)
    p.close()
    p.flush()
    return [b for b in p.blocks if b.sentences]


def score(sentences):
    words = [w for s in sentences for w in WORD.findall(s)]
    if not words or not sentences:
        return 0, 0, None, None
    syl = sum(word_syllables(w) for w in words)
    wps, spw = len(words) / len(sentences), syl / len(words)
    return len(words), syl, round(0.39 * wps + 11.8 * spw - 15.59, 1), round(206.835 - 1.015 * wps - 84.6 * spw, 1)


def load_jargon(path):
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        terms = data.get("terms", data) if isinstance(data, dict) else None
        if not isinstance(terms, dict):
            raise ValueError("expected {\"terms\": {\"word\": {\"value\": \"plainer\"}}}")
        out = {}
        for k, v in terms.items():
            if k in ("about", "checked", "verified"):
                continue
            out[k.strip().lower()] = (v.get("value") if isinstance(v, dict) else v) or ""
        return out
    out = {}
    for ln in path.read_text(encoding="utf-8").splitlines():
        ln = ln.split("#", 1)[0].strip()
        if ln:
            term, _, plain = ln.partition("=")
            out[term.strip().lower()] = plain.strip()
    return out


def snippet(s, n=12):
    w = s.split()
    return " ".join(w[:n]) + (" ..." if len(w) > n else "")


def gather(paths):
    files, skipped = [], []
    for p in paths:
        if p.is_dir():
            for f in sorted(p.rglob("*")):
                if f.is_file() and not any(part.startswith(".") or part == "node_modules" for part in f.parts[len(p.parts):]):
                    if f.suffix.lower() in TEXT_TYPES:
                        files.append(f)
                    elif f.suffix.lower() in SKIP_TYPES:
                        skipped.append(f)
        elif p.suffix.lower() in TEXT_TYPES:
            files.append(p)
        else:
            skipped.append(p)
    return files, skipped


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="*", type=pathlib.Path, help="files or folders to check")
    ap.add_argument("--target-grade", type=float, help="the highest Flesch-Kincaid grade the user accepts")
    ap.add_argument("--min-ease", type=float, help="fail a document whose Flesch reading ease is below this")
    ap.add_argument("--max-sentence-words", type=int)
    ap.add_argument("--paragraph-margin", type=float)
    ap.add_argument("--min-paragraph-words", type=int)
    ap.add_argument("--min-document-words", type=int)
    ap.add_argument("--jargon", type=pathlib.Path, help="jargon list (.json or .txt); default references/jargon.json")
    ap.add_argument("--no-jargon", action="store_true", help="skip the jargon check")
    ap.add_argument("--thresholds", type=pathlib.Path, default=THRESHOLDS)
    ap.add_argument("--report", type=pathlib.Path, help="write findings as JSON to this NEW file")
    args = ap.parse_args()

    if not args.paths:
        print("blocked: no file or folder given")
        return 2
    if args.target_grade is None:
        print("blocked: no target grade; ask the user for one and pass --target-grade N (for example 8)")
        return 2
    if args.report and args.report.exists():
        print(f"blocked: {args.report} exists; the report is written only to a new file")
        return 2
    for p in args.paths:
        if not p.exists():
            print(f"blocked: {p} does not exist")
            return 2
    try:
        th = json.loads(args.thresholds.read_text(encoding="utf-8"))
        lim = {k: th[k]["value"] for k in ("max_sentence_words", "paragraph_margin", "min_paragraph_words",
                                           "min_document_words", "passive_warn_percent")}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"blocked: cannot read the thresholds file {args.thresholds}: {exc}")
        return 2
    for k in ("max_sentence_words", "paragraph_margin", "min_paragraph_words", "min_document_words"):
        if getattr(args, k) is not None:
            lim[k] = getattr(args, k)
        else:
            print(f"note: {k} = {lim[k]} from {args.thresholds.name} (unverified default)")
    jargon = {}
    if not args.no_jargon:
        jpath = args.jargon or JARGON
        if not jpath.exists():
            print(f"blocked: jargon list {jpath} does not exist")
            return 2
        try:
            jargon = load_jargon(jpath)
        except (OSError, ValueError, AttributeError) as exc:
            print(f"blocked: cannot read the jargon list {jpath}: {exc}")
            return 2
        if not args.jargon:
            print(f"note: jargon list is the example set in references/{JARGON.name} ({len(jargon)} terms); "
                  "pass --jargon with your own list")
        else:
            print(f"jargon list: {jpath} ({len(jargon)} terms)")
    jpat = [(t, re.compile(r"(?<![\w-])" + r"\s+".join(map(re.escape, t.split())) + r"(?![\w-])", re.I))
            for t in sorted(jargon, key=len, reverse=True) if t]

    files, skipped = gather(args.paths)
    fails, unverified, warns, docs = [], [], [], []
    for f in skipped:
        unverified.append(f"{f}: {f.suffix or 'no extension'} is not read; export it to .md, .html or .txt")
    if not files:
        print("blocked: no .md, .html, .htm or .txt files found in " + ", ".join(map(str, args.paths)))
        for u in unverified:
            print("NOT VERIFIED " + u)
        return 2

    tgt = args.target_grade
    print(f"target grade {tgt:g}; paragraphs fail above {tgt + lim['paragraph_margin']:g}; "
          f"sentences fail over {lim['max_sentence_words']} words"
          + (f"; ease fails below {args.min_ease:g}" if args.min_ease is not None else ""))
    for f in files:
        try:
            text = f.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            unverified.append(f"{f}: cannot read as UTF-8 text ({exc.__class__.__name__})")
            continue
        blocks = html_blocks(text) if f.suffix.lower() in (".html", ".htm") else md_blocks(text)
        body = [b for b in blocks if not b.heading]
        sents = [s for b in body for s in b.sentences]
        words, syl, grade, ease = score(sents)
        doc = {"file": str(f), "words": words, "sentences": len(sents), "syllables": syl, "grade": grade,
               "ease": ease, "paragraphs": []}
        docs.append(doc)
        if words < lim["min_document_words"]:
            print(f"{f}: {words} words, {len(sents)} sentences; too short to score")
            unverified.append(f"{f}: document grade not scored, {words} words is under {lim['min_document_words']}")
        else:
            print(f"{f}: {words} words, {len(sents)} sentences, grade {grade}, ease {ease}")
            if grade > tgt:
                fails.append(f"{f}: document grade {grade} is above the target {tgt:g}")
            if args.min_ease is not None and ease < args.min_ease:
                fails.append(f"{f}: reading ease {ease} is below the minimum {args.min_ease:g}")
        for b in blocks:
            if b.heading:
                joined = " ".join(b.sentences)
                for t, rx in jpat:
                    hits = rx.findall(joined)
                    if hits:
                        fails.append(f"{f}:{b.line}: jargon \"{t}\" in a heading"
                                     + (f", try \"{jargon[t]}\"" if jargon[t] else ""))
                        joined = rx.sub(" ", joined)
        passive = 0
        for n, b in enumerate(body, 1):
            pw, _, pg, pe = score(b.sentences)
            entry = {"paragraph": n, "line": b.line, "words": pw, "grade": None, "ease": None}
            if pw >= lim["min_paragraph_words"]:
                entry.update(grade=pg, ease=pe)
                if pg > tgt + lim["paragraph_margin"]:
                    fails.append(f"{f}:{b.line}: paragraph {n} grade {pg} (ease {pe}, {pw} words) is more than "
                                 f"{lim['paragraph_margin']:g} above the target {tgt:g}: \"{snippet(b.sentences[0])}\"")
            doc["paragraphs"].append(entry)
            for s in b.sentences:
                wc = len(WORD.findall(s))
                if wc > lim["max_sentence_words"]:
                    fails.append(f"{f}:{b.line}: long sentence, {wc} words (limit {lim['max_sentence_words']}): "
                                 f"\"{snippet(s)}\"")
                m = PASSIVE.search(s)
                if m and m.group(1).lower() not in NOT_PARTICIPLE:
                    passive += 1
                    warns.append(f"{f}:{b.line}: may be passive, \"{m.group(0)}\" in \"{snippet(s)}\"")
            joined = " ".join(b.sentences)
            for t, rx in jpat:
                hits = rx.findall(joined)
                if hits:
                    plain = jargon[t]
                    fails.append(f"{f}:{b.line}: jargon \"{t}\"" + (f" x{len(hits)}" if len(hits) > 1 else "")
                                 + (f", try \"{plain}\"" if plain else ""))
                    joined = rx.sub(" ", joined)
        if sents:
            pct = round(100 * passive / len(sents))
            doc["passive_percent"] = pct
            if pct > lim["passive_warn_percent"]:
                warns.append(f"{f}: {pct}% of sentences may be passive (warns above {lim['passive_warn_percent']}%)")

    scored = [d for d in docs if d["words"] >= lim["min_document_words"]]
    print(f"checked {len(docs)} file(s): {len(scored)} scored for grade; "
          f"{sum(len(d['paragraphs']) for d in docs)} paragraphs")
    print("scores use an English syllable rule of thumb; other tools can differ by about a grade")
    for x in fails:
        print("FAIL " + x)
    for x in unverified:
        print("NOT VERIFIED " + x)
    for x in warns:
        print("WARN " + x)
    if args.report:
        try:
            with open(args.report, "x", encoding="utf-8") as fh:
                json.dump({"target_grade": tgt, "limits": lim, "documents": docs, "fail": fails,
                           "not_verified": unverified, "warn": warns}, fh, indent=2)
            print(f"report written to {args.report}")
        except OSError as exc:
            print(f"blocked: cannot write the report {args.report}: {exc}")
            return 2
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s) against target grade {tgt:g}"
              + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be scored; see NOT VERIFIED lines")
        return 2
    print(f"RESULT pass: {len(docs)} file(s) at or below grade {tgt:g}, no long sentences or jargon found")
    return 0


if __name__ == "__main__":
    sys.exit(main())
