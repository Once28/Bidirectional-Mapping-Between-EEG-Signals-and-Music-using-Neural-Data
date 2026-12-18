#!/usr/bin/env python3
"""Check marketing copy for a medicine against the approved claims, indications and safety text. Read-only.

  label_claim_check.py copy.md --approved approved.csv
  label_claim_check.py copy.html --approved approved.json --rules my-rules.json --report review.json

The copy is a .txt, .md or .html file. The approved file lists, one per row, what the label and the
approved claims list allow:
  CSV   columns id, type, text      (type is claim, indication or safety)
  JSON  [{"id": "C1", "type": "claim", "text": "..."}, ...]
  claim       an approved claim sentence
  indication  an approved indication, e.g. "moderate to severe plaque psoriasis in adults"
  safety      a fair-balance safety statement that has to appear in the copy

What it checks, per sentence of the copy:
  claims       a sentence with a number, a superlative, an indication phrase or a claim word is a claim.
               Its similarity to the nearest approved claim (the higher of a character ratio and a word
               overlap score) has to reach the paraphrase threshold; at the match threshold it is the
               approved wording, between the two it passes and is listed for a reviewer.
  numbers      every number in a claim appears in the approved claim it matched (65% is not 75%)
  superlatives best, only, first, safest ... fail unless the matched approved claim uses the same word
  negation     a not, no or never that the matched approved claim lacks (or the reverse) fails
  indications  the condition after "treats", "indicated for", "for adults with" ... has to be covered by
               an approved indication; extra condition words fail, and so does leaving out a key word of
               the approved indication ("psoriasis" where it says "plaque psoriasis")
And for the whole copy:
  fair balance every safety row appears in the copy (each of its sentences at the match threshold)
Sentences under a safety heading (Important Safety Information) are checked for fair balance only.

Thresholds and word lists come from references/claim-rules.json (or --rules). They are mstack defaults,
not verified against a primary source; the script says so. Similarity is wording only: a claim that
means the same in other words fails and goes to a reviewer. Not regulatory or legal advice.

--report writes the findings as JSON to a NEW file; it refuses to overwrite.

Exit codes: 0 = pass, 1 = fail (an unapproved claim, a changed number, a superlative, an unapproved
            indication, a missing safety statement), 2 = not verified (no indication or safety rows to
            check against) or blocked (no copy, no approved claims, unreadable files).
            The last line printed is the result.
"""
import argparse
import csv
import difflib
import html
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
RULES_FILE = HERE.parent / "references" / "claim-rules.json"
STOP = set("a an the and or of to in on for with is are be it this that was were has have by at as from your you "
           "our we its their can may will".split())
TYPES = {"claim", "indication", "safety"}


def norm(text):
    t = html.unescape(str(text)).lower()
    t = t.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    t = re.sub(r"[‐-―]", "-", t)
    t = re.sub(r"[®™©]", "", t)
    t = re.sub(r"[^a-z0-9%#.\-' ]+", " ", t)
    t = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def words(text):
    return re.findall(r"#?\d+(?:\.\d+)?%?|[a-z]+(?:[-'][a-z]+)*", norm(text))


def content(text):
    return {w for w in words(text) if w not in STOP}


NEGATIONS = {"not", "no", "never", "cannot", "nor", "none"}


def negations(text):
    return sum(1 for w in words(text) if w in NEGATIONS or w.endswith("n't"))


def numbers(text):
    return re.findall(r"\d+(?:\.\d+)?", norm(text))


def similarity(a, b):
    na, nb = norm(a), norm(b)
    seq = difflib.SequenceMatcher(None, na, nb).ratio()
    ca, cb = content(a), content(b)
    dice = 2 * len(ca & cb) / (len(ca) + len(cb)) if ca or cb else 0.0
    return max(seq, dice)


def has_phrase(text, phrase):
    return re.search(r"(?<![a-z0-9#])" + re.escape(norm(phrase)) + r"(?![a-z0-9])", norm(text)) is not None


def split_sentences(text):
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(#*])|\n", text) if s.strip()]


def read_copy(path):
    raw = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix.lower() in (".html", ".htm"):
        raw = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", raw)
        raw = re.sub(r"(?i)<h[1-6][^>]*>", "\n# ", raw)
        raw = re.sub(r"(?i)</?(p|div|li|br|h[1-6]|tr|section)[^>]*>", "\n", raw)
        raw = html.unescape(re.sub(r"<[^>]+>", " ", raw))
    return raw


def copy_sentences(raw, safety_heads):
    """(sentence, in_safety_section) for each sentence; headings switch the section."""
    out, in_safety = [], False
    for line in raw.splitlines():
        s = line.strip()
        if not s:
            continue
        is_heading = s.startswith("#") or (len(s) < 60 and s.isupper())
        clean = re.sub(r"^[#>*\-+\s]+|^\d+[.)]\s+", "", s).strip()
        clean = re.sub(r"[*_`]+", "", clean).strip()
        if is_heading:
            in_safety = any(norm(clean) == h or norm(clean).startswith(h + " ") for h in safety_heads)
            continue
        for sent in split_sentences(clean):
            out.append((sent, in_safety))
    return out


def read_approved(path):
    rows = []
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data = data.get("items") or data.get("claims") or []
        for i, r in enumerate(data, 1):
            rows.append({"id": str(r.get("id") or f"row{i}"), "type": str(r.get("type", "")).strip().lower(),
                         "text": str(r.get("text", "")).strip()})
    else:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            heads = {(h or "").strip().lower(): h for h in (reader.fieldnames or [])}
            textcol = heads.get("text") or heads.get("claim") or heads.get("statement")
            typecol = heads.get("type") or heads.get("kind")
            idcol = heads.get("id")
            if not textcol:
                raise ValueError(f"no text column; columns seen: {', '.join(reader.fieldnames or [])}")
            for i, r in enumerate(reader, 1):
                rows.append({"id": (r.get(idcol) or f"row{i}").strip() if idcol else f"row{i}",
                             "type": (r.get(typecol) or "claim").strip().lower() if typecol else "claim",
                             "text": (r.get(textcol) or "").strip()})
    return [r for r in rows if r["text"]]


def load_rules(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    rules = {k: v["value"] for k, v in data.items() if isinstance(v, dict) and "value" in v}
    unverified = sorted(k for k, v in data.items() if isinstance(v, dict) and v.get("verified") is False)
    need = ["match_threshold", "paraphrase_threshold", "superlatives", "indication_cues", "indication_stop_words",
            "indication_filler", "claim_stems", "safety_headings"]
    missing = [k for k in need if k not in rules]
    if missing:
        raise ValueError(f"rules file lacks {', '.join(missing)}")
    rules["match_threshold"] = float(rules["match_threshold"])
    rules["paraphrase_threshold"] = float(rules["paraphrase_threshold"])
    return rules, unverified


def condition_after_cue(sentence, cues, stops):
    """The condition words after the first indication cue, or None."""
    n = norm(sentence)
    for cue in sorted(cues, key=len, reverse=True):
        m = re.search(r"(?<![a-z0-9])" + re.escape(norm(cue)) + r"(?![a-z0-9])", n)
        if m:
            tail = re.findall(r"[a-z0-9%#.\-']+", n[m.end():])
            cond = []
            for w in tail:
                if w in stops or re.match(r"\d", w):
                    break
                cond.append(w)
            if cond:
                rest = n[:m.start()] + " " + " ".join(tail[len(cond):])
                return cue, cond, rest
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("copy", type=pathlib.Path, help="marketing copy: .txt, .md or .html")
    ap.add_argument("--approved", type=pathlib.Path, required=True, help="approved claims, indications and safety text (.csv or .json)")
    ap.add_argument("--rules", type=pathlib.Path, default=RULES_FILE, help="thresholds and word lists (default: references/claim-rules.json)")
    ap.add_argument("--report", type=pathlib.Path, help="write findings as JSON to this NEW file")
    args = ap.parse_args()

    if not args.copy.is_file():
        print(f"blocked: copy file {args.copy} does not exist")
        return 2
    if not args.approved.is_file():
        print(f"blocked: approved file {args.approved} does not exist")
        return 2
    if args.report and args.report.exists():
        print(f"blocked: {args.report} exists; the report is only written to a new file")
        return 2
    try:
        rules, unverified_rules = load_rules(args.rules)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"blocked: cannot read the rules file {args.rules}: {exc}")
        return 2
    try:
        approved = read_approved(args.approved)
    except (OSError, ValueError, AttributeError, csv.Error) as exc:
        print(f"blocked: cannot read the approved file {args.approved}: {exc}")
        return 2
    bad_types = sorted({r["type"] for r in approved} - TYPES)
    if bad_types:
        print(f"blocked: approved file has type(s) {', '.join(bad_types)}; use claim, indication or safety")
        return 2
    claims = [r for r in approved if r["type"] == "claim"]
    indications = [r for r in approved if r["type"] == "indication"]
    safety = [r for r in approved if r["type"] == "safety"]
    if not claims:
        print(f"blocked: no approved claims (type claim) in {args.approved}")
        return 2
    try:
        raw = read_copy(args.copy)
    except OSError as exc:
        print(f"blocked: cannot read {args.copy}: {exc}")
        return 2
    sents = copy_sentences(raw, [norm(h) for h in rules["safety_headings"]])
    if not sents:
        print(f"blocked: no text found in {args.copy}")
        return 2

    mt, pt = rules["match_threshold"], rules["paraphrase_threshold"]
    print(f"checked: {args.copy} ({len(sents)} sentences) against {args.approved} "
          f"({len(claims)} claims, {len(indications)} indications, {len(safety)} safety statements)")
    print(f"thresholds: match {mt:.2f}, paraphrase {pt:.2f} (from {args.rules.name})")
    if unverified_rules:
        print(f"note: rule values not verified against a primary source: {', '.join(unverified_rules)}")

    fails, unverified, review, findings = [], [], [], []
    safety_sents = [(r["id"], s) for r in safety for s in split_sentences(r["text"])]
    ind_words = [(r["id"], {w for w in words(r["text"])}) for r in indications]
    filler = set(rules["indication_filler"])
    n_claims = matched = 0

    for sent, in_safety in sents:
        if in_safety:
            continue
        if safety_sents and max(similarity(sent, s) for _, s in safety_sents) >= pt:
            continue
        ws = words(sent)
        supers = [p for p in rules["superlatives"] if has_phrase(sent, p)]
        cue = condition_after_cue(sent, rules["indication_cues"], set(rules["indication_stop_words"]))
        is_claim = (numbers(sent) or supers or cue
                    or any(w.startswith(tuple(rules["claim_stems"])) for w in ws))
        if not is_claim:
            continue
        n_claims += 1
        short = sent if len(sent) <= 90 else sent[:87] + "..."
        left = None
        if cue:
            cue_text, cond, rest = cue
            rest_plain = not (numbers(rest) or supers or any(w.startswith(tuple(rules["claim_stems"]))
                                                            for w in words(rest))) and len(content(rest)) <= 3
            if not ind_words:
                unverified.append(f'"{short}": indication "{" ".join(cond)}" (no indication rows to check against)')
                if rest_plain:
                    continue
            else:
                def uncovered(iw):
                    return [w for w in cond if w not in iw and w not in filler]
                best_ind = min(ind_words, key=lambda x: len(uncovered(x[1])))
                left = uncovered(best_ind[1])
                if left:
                    fails.append(f'"{short}": unapproved indication "{" ".join(cond)}" after "{cue_text}"; '
                                 f'not in any approved indication: {", ".join(left)}')
                    findings.append({"sentence": sent, "result": "unapproved indication", "words": left})
                    for p in supers:
                        fails.append(f'"{short}": superlative "{p}" with no approved claim behind it')
                    continue
                # every key word of the approved indication must be there too: "psoriasis" alone
                # is broader than "plaque psoriasis"
                def dropped(iw):
                    return sorted(w for w in iw if w not in cond and w not in filler and w not in STOP
                                  and not re.match(r"#?\d", w))
                best_ind = min((x for x in ind_words if not uncovered(x[1])), key=lambda x: len(dropped(x[1])))
                gone = dropped(best_ind[1])
                if gone:
                    fails.append(f'"{short}": indication "{" ".join(cond)}" is broader than approved indication '
                                 f'{best_ind[0]}; leaves out: {", ".join(gone)}')
                    findings.append({"sentence": sent, "result": "broadened indication", "indication": best_ind[0],
                                     "words": gone})
                    continue
                # the indication part is approved: judge the rest of the sentence as the claim
                if rest_plain:
                    matched += 1
                    findings.append({"sentence": sent, "result": "approved indication", "indication": best_ind[0]})
                    continue
        texts = [sent] + ([cue[2]] if cue and left == [] else [])
        best, score = max(((c, max(similarity(t, c["text"]) for t in texts)) for c in claims), key=lambda x: x[1])
        if score >= pt:
            matched += 1
            kind = "matches" if score >= mt else "paraphrases"
            if score < mt:
                added = sorted(content(sent) - content(best["text"]))
                review.append(f'"{short}" paraphrases {best["id"]} (similarity {score:.2f})'
                              + (f'; words not in {best["id"]}: {", ".join(added)}' if added else ""))
            if negations(sent) != negations(best["text"]):
                fails.append(f'"{short}": negation (not, no, never) differs from approved claim {best["id"]} '
                             f'("{best["text"]}")')
            extra = sorted(set(numbers(sent)) - set(numbers(best["text"])), key=float)
            if extra:
                fails.append(f'"{short}": number(s) {", ".join(extra)} not in approved claim {best["id"]} '
                             f'("{best["text"]}")')
            for p in supers:
                if not has_phrase(best["text"], p):
                    fails.append(f'"{short}": superlative "{p}" is not in approved claim {best["id"]}')
            findings.append({"sentence": sent, "result": kind, "claim": best["id"], "similarity": round(score, 2)})
        else:
            fails.append(f'"{short}": unapproved claim, nearest is {best["id"]} at similarity {score:.2f} '
                         f'(needs {pt:.2f})')
            for p in supers:
                fails.append(f'"{short}": superlative "{p}" with no approved claim behind it')
            findings.append({"sentence": sent, "result": "unapproved", "nearest": best["id"], "similarity": round(score, 2)})

    if n_claims and not safety:
        unverified.append("fair balance: no safety rows in the approved file, so the safety text was not checked")
    if not n_claims:
        safety_sents = []
        print("fair balance: not needed, the copy makes no claims")
    whole = [s for s, _ in sents]
    present = 0
    for sid, ss in safety_sents:
        best = max((similarity(ss, s) for s in whole), default=0.0)
        if best >= mt or norm(ss) in norm(raw):
            present += 1
        else:
            fails.append(f'fair balance: safety statement {sid} missing ("{ss}"; best similarity {best:.2f})')
            findings.append({"safety": sid, "result": "missing", "text": ss})

    print(f"claims: {n_claims} claim sentence(s), {matched} within threshold of an approved claim")
    if safety_sents:
        print(f"fair balance: {present} of {len(safety_sents)} safety sentence(s) found")
    for x in review:
        print(f"REVIEW {x}")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")

    if args.report:
        try:
            with open(args.report, "x", encoding="utf-8") as fh:
                json.dump({"copy": str(args.copy), "approved": str(args.approved), "findings": findings,
                           "fails": fails, "not_verified": unverified, "review": review}, fh, indent=2)
            print(f"report: {args.report}")
        except OSError as exc:
            print(f"blocked: cannot write the report {args.report}: {exc}")
            return 2

    print("Wording check only, against the approved file given; not regulatory or legal advice. "
          "A qualified reviewer signs off.")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked")
        return 2
    if not n_claims:
        print("RESULT pass: no claim sentences found; nothing to check against the approved claims")
        return 0
    print(f"RESULT pass: {n_claims} claim(s) within threshold, numbers and superlatives supported, fair balance present")
    return 0


if __name__ == "__main__":
    sys.exit(main())
