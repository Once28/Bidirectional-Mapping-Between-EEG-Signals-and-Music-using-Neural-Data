#!/usr/bin/env python3
"""Check help articles (Markdown or HTML) against the product. Read-only.

  help_docs_check.py docs/                                   links and screenshots only
  help_docs_check.py docs/ --strings ui-strings.json         also check named buttons, menus and settings
  help_docs_check.py help/ --source src/ --min-version 3.0   names searched in source code; old articles fail
  help_docs_check.py article.md --strings en.json --strings menus.properties --root docs/

What it checks, per article (.md, .markdown, .html, .htm under the path given):
  links        every internal link resolves: the file exists (also tried with .md, .html, /index.md,
               /index.html), and a #anchor exists as a heading, an id or a named anchor in the target.
               Links starting with / are resolved against --root (default: the docs path).
               Web links (http, https) are listed and not fetched; mailto: and tel: are skipped.
  screenshots  every local image (Markdown ![..](..), <img src>) exists and is not an empty file.
  ui names     every bold name (**Save**, __Save__, <b>, <strong>) is found in a --strings file or as a
               quoted literal in a --source folder. A menu path such as **Settings > Billing** is split and
               each part is checked. Words in references/defaults.json (Note, Tip, Warning) are skipped, and
               bold runs of more than --max-words words are treated as emphasis and counted, not checked.
               Without --strings or --source this check does not run and is reported as not verified.
  version      with --min-version, each article states the product version it was written for (front
               matter version / product_version / applies_to, <meta name="product-version">, or a line
               "Applies to version 2.4"). Older than --min-version fails; no stated version is not verified.

Strings files: .json (every string value, nested), .properties and .strings (key = value),
.po (msgstr, or msgid when msgstr is empty), Android .xml (<string>), .csv (every cell), anything else one
name per line. Names compare without case, extra spaces, a trailing colon or ellipsis, and & accelerators.

It does not open the product, click anything or fetch web pages. A name found in the strings file proves the
label exists somewhere in the product, not that it sits on the screen the article describes.

Exit codes: 0 = pass, 1 = fail (a broken link or anchor, a missing or empty screenshot, a name not found,
            an article older than --min-version),
            2 = not verified (no strings or source to check names against, an article with no stated version)
                or blocked (no articles, a path or strings file that cannot be read, a bad --min-version).
            The last line printed is the result.
"""
import argparse
import csv
import html
import io
import json
import pathlib
import re
import sys
import urllib.parse
from html.parser import HTMLParser

HERE = pathlib.Path(__file__).resolve().parent
DEFAULTS_FILE = HERE.parent / "references" / "defaults.json"
ARTICLE_EXT = {".md", ".markdown", ".html", ".htm"}
SOURCE_EXT = {".js", ".jsx", ".ts", ".tsx", ".vue", ".svelte", ".html", ".htm", ".py", ".rb", ".go", ".java",
              ".kt", ".swift", ".m", ".cs", ".php", ".dart", ".rs", ".json", ".xml", ".strings", ".properties",
              ".po", ".yml", ".yaml", ".erb", ".hbs", ".jinja", ".j2", ".twig", ".txt", ".resx", ".xib",
              ".storyboard", ".elm", ".ex", ".exs", ".scala", ".c", ".cpp", ".h", ".hpp", ".mjs", ".cjs"}
SKIP_DIRS = {".git", "node_modules", "dist", "build", ".next", "vendor", "__pycache__", ".venv", "venv", "target"}
MENU_SPLIT = re.compile(r"\s*(?:>|→|›|»|->)\s*")
VERSION_LINE = re.compile(
    r"(?i)^\W*(?:applies to|product version|tested on|written for|valid for)(?:\s+version)?\s*:?\s*v?(\d+(?:\.\d+)*)")
FRONT_KEYS = ("product_version", "version", "applies_to", "tested_on", "written_for")


def load_defaults():
    try:
        data = json.loads(DEFAULTS_FILE.read_text())
        return [w.lower() for w in data["ignore_bold"]["value"]], int(data["max_words"]["value"])
    except (OSError, ValueError, KeyError, TypeError):
        return ["note", "tip", "warning", "important", "caution", "example"], 6


def norm_name(s):
    s = html.unescape(s)
    s = s.replace("&", "") if re.search(r"&\w", s) else s
    s = re.sub(r"\s+", " ", s).strip().strip("\"'`")
    s = re.sub(r"(\.\.\.|…|:)$", "", s).strip()
    return s.lower()


def parse_version(text):
    if not re.fullmatch(r"v?\d+(\.\d+)*", text.strip()):
        return None
    return tuple(int(p) for p in text.strip().lstrip("v").split("."))


def vcmp(a, b):
    n = max(len(a), len(b))
    a, b = a + (0,) * (n - len(a)), b + (0,) * (n - len(b))
    return (a > b) - (a < b)


# ---------- strings and source ----------

def strings_from_file(path):
    """Return the set of normalised UI names in one strings file. Raises ValueError if unreadable."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        raise ValueError(f"cannot read {path}: {e}")
    ext = path.suffix.lower()
    out = []
    if ext == ".json":
        try:
            data = json.loads(text)
        except ValueError as e:
            raise ValueError(f"{path} is not valid JSON: {e}")

        def walk(o):
            if isinstance(o, str):
                out.append(o)
            elif isinstance(o, dict):
                for v in o.values():
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)
        walk(data)
    elif ext in (".properties", ".strings"):
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith(("#", "!", "//", "/*", "*")):
                continue
            m = re.match(r'^"?(.*?)"?\s*[=:]\s*"?(.*?)"?;?$', line)
            if m:
                out.append(m.group(2))
    elif ext == ".po":
        msgid = None
        for line in text.splitlines():
            m = re.match(r'^(msgid|msgstr)\s+"(.*)"\s*$', line.strip())
            if m and m.group(1) == "msgid":
                msgid = m.group(2)
            elif m:
                out.append(m.group(2) or (msgid or ""))
    elif ext == ".xml":
        out += re.findall(r"<string[^>]*>(.*?)</string>", text, re.S)
        out += re.findall(r"<item[^>]*>(.*?)</item>", text, re.S)
    elif ext == ".csv":
        for row in csv.reader(io.StringIO(text)):
            out += row
    else:
        out = text.splitlines()
    names = {norm_name(s) for s in out if s and s.strip()}
    names.discard("")
    if not names:
        raise ValueError(f"{path} has no strings in it")
    return names


def source_texts(folders):
    texts, count = [], 0
    for folder in folders:
        for p in sorted(folder.rglob("*")):
            if any(part in SKIP_DIRS for part in p.parts) or not p.is_file():
                continue
            if p.suffix.lower() not in SOURCE_EXT:
                continue
            try:
                if p.stat().st_size > 2_000_000:
                    continue
                texts.append(html.unescape(p.read_text(encoding="utf-8", errors="replace")).lower())
                count += 1
            except OSError:
                continue
    return texts, count


def in_source(name, texts):
    pat = re.compile(r"[\"'`>]\s*" + re.escape(name).replace(r"\ ", r"\s+") + r"\s*(?:\.\.\.|…|:)?\s*[\"'`<]")
    return any(pat.search(t) for t in texts)


# ---------- articles ----------

def slugify(text):
    s = re.sub(r"<[^>]+>", "", text).strip().lower()
    s = re.sub(r"[^\w\- ]", "", s, flags=re.UNICODE)
    return s.replace(" ", "-")


class HtmlScan(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links, self.images, self.bold, self.anchors, self.meta_version = [], [], [], set(), None
        self._bold_depth, self._bold_buf, self._bold_line = 0, [], 0
        self._head_tag, self._head_buf = None, []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        line = self.getpos()[0]
        if tag in ("code", "pre", "script", "style"):
            self._skip += 1
        if a.get("id"):
            self.anchors.add(a["id"])
        if tag == "a" and a.get("name"):
            self.anchors.add(a["name"])
        if tag == "a" and a.get("href") is not None:
            self.links.append((a["href"], line))
        if tag == "img":
            self.images.append((a.get("src") or "", line))
        if tag == "meta" and (a.get("name") or "").lower() in ("product-version", "product_version", "version"):
            self.meta_version = (a.get("content") or "", line)
        if tag in ("b", "strong") and not self._skip:
            if self._bold_depth == 0:
                self._bold_buf, self._bold_line = [], line
            self._bold_depth += 1
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._head_tag, self._head_buf = tag, []

    def handle_endtag(self, tag):
        if tag in ("code", "pre", "script", "style") and self._skip:
            self._skip -= 1
        if tag in ("b", "strong") and self._bold_depth:
            self._bold_depth -= 1
            if self._bold_depth == 0:
                self.bold.append(("".join(self._bold_buf), self._bold_line))
        if tag == self._head_tag:
            self.anchors.add(slugify("".join(self._head_buf)))
            self._head_tag = None

    def handle_data(self, data):
        if self._bold_depth:
            self._bold_buf.append(data)
        if self._head_tag:
            self._head_buf.append(data)


def scan_markdown(text):
    """Return links, images, bold, anchors, version (value, line) for a Markdown article."""
    lines = text.splitlines()
    clean, fence = [], None
    for ln in lines:
        m = re.match(r"^\s*(```+|~~~+)", ln)
        if fence:
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence):
                fence = None
            clean.append("")
            continue
        if m:
            fence = m.group(1)
            clean.append("")
            continue
        clean.append(re.sub(r"`[^`]*`", "", ln))
    version = None
    body_start = 0
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() in ("---", "..."):
                body_start = i + 1
                break
            m = re.match(r"^\s*([A-Za-z_\-]+)\s*:\s*[\"']?v?([^\"'\s#]+)", lines[i])
            if m and m.group(1).lower().replace("-", "_") in FRONT_KEYS and version is None:
                version = (m.group(2), i + 1)
        for i in range(body_start):
            clean[i] = ""
    links, images, bold, anchors, seen = [], [], [], set(), {}
    for i, ln in enumerate(clean, 1):
        if version is None:
            m = VERSION_LINE.match(re.sub(r"[*_]", "", ln))
            if m:
                version = (m.group(1), i)
        h = re.match(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$", ln)
        if h:
            explicit = re.search(r"\{#([\w\-]+)\}\s*$", h.group(1))
            if explicit:
                anchors.add(explicit.group(1))
            base = slugify(re.sub(r"\{#[\w\-]+\}\s*$", "", h.group(1)))
            n = seen.get(base, 0)
            anchors.add(base if n == 0 else f"{base}-{n}")
            seen[base] = n + 1
        for m in re.finditer(r"""(?:id|name)\s*=\s*["']([^"']+)["']""", ln):
            anchors.add(m.group(1))
        for m in re.finditer(r"(!?)\[((?:[^\[\]]|\[[^\]]*\])*)\]\(\s*(<[^>]*>|[^)\s]*)(?:\s+[\"'(][^)]*)?\)", ln):
            target = m.group(3).strip("<>")
            (images if m.group(1) else links).append((target, i))
        rd = re.match(r"^\s{0,3}\[[^\]]+\]:\s*<?([^\s>]+)>?", ln)
        if rd:
            links.append((rd.group(1), i))
        for m in re.finditer(r"""<a\s[^>]*href\s*=\s*["']([^"']*)["']""", ln, re.I):
            links.append((m.group(1), i))
        for m in re.finditer(r"""<img\s[^>]*src\s*=\s*["']([^"']*)["']""", ln, re.I):
            images.append((m.group(1), i))
        no_links = re.sub(r"!?\[([^\[\]]*)\]\([^)]*\)", r"\1", ln)
        for m in re.finditer(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1", no_links):
            bold.append((m.group(2), i))
        for m in re.finditer(r"<(b|strong)>(.*?)</\1>", no_links, re.I):
            bold.append((re.sub(r"<[^>]+>", "", m.group(2)), i))
    return links, images, bold, anchors, version


def scan_article(path):
    text = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix.lower() in (".md", ".markdown"):
        return scan_markdown(text)
    p = HtmlScan()
    p.feed(text)
    version = None
    if p.meta_version:
        version = p.meta_version
    else:
        for i, ln in enumerate(text.splitlines(), 1):
            m = VERSION_LINE.match(re.sub(r"<[^>]+>", "", ln).strip())
            if m:
                version = (m.group(1), i)
                break
    return p.links, p.images, p.bold, p.anchors, version


ANCHOR_CACHE = {}


def anchors_of(path):
    if path not in ANCHOR_CACHE:
        try:
            ANCHOR_CACHE[path] = scan_article(path)[3]
        except OSError:
            ANCHOR_CACHE[path] = set()
    return ANCHOR_CACHE[path]


def resolve(target, article, root):
    """Return (kind, path or None, fragment). kind: external, skip, local."""
    t = target.strip()
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*:", t) or t.startswith("//"):
        scheme = t.split(":", 1)[0].lower()
        return ("external" if scheme in ("http", "https") or t.startswith("//") else "skip"), None, ""
    t = urllib.parse.unquote(t)
    path_part, _, frag = t.partition("#")
    path_part = path_part.split("?", 1)[0]
    if path_part == "":
        return "local", article, frag
    base = root if path_part.startswith("/") else article.parent
    p = (base / path_part.lstrip("/"))
    for cand in (p, p.with_name(p.name + ".md"), p.with_name(p.name + ".html"), p / "index.md", p / "index.html",
                 p / "README.md"):
        if cand.is_file():
            return "local", cand, frag
    if p.is_dir():
        return "local", p, frag
    return "local", None, frag


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("docs", type=pathlib.Path, help="a help article or a folder of them")
    ap.add_argument("--strings", type=pathlib.Path, action="append", default=[],
                    help="UI strings file (repeatable)")
    ap.add_argument("--source", type=pathlib.Path, action="append", default=[],
                    help="source folder to search for UI names (repeatable)")
    ap.add_argument("--root", type=pathlib.Path, help="folder that links starting with / resolve against")
    ap.add_argument("--min-version", help="oldest product version an article may be written for, e.g. 3.0")
    ap.add_argument("--max-words", type=int, help="bold runs longer than this are emphasis, not UI names")
    args = ap.parse_args()

    if not args.docs.exists():
        print(f"blocked: {args.docs} does not exist")
        return 2
    articles = [args.docs] if args.docs.is_file() else sorted(
        p for p in args.docs.rglob("*") if p.is_file() and p.suffix.lower() in ARTICLE_EXT
        and not any(part in SKIP_DIRS for part in p.parts))
    if not articles or articles[0].suffix.lower() not in ARTICLE_EXT:
        print(f"blocked: no help articles (.md, .markdown, .html, .htm) found in {args.docs}")
        return 2
    root = (args.root or (args.docs if args.docs.is_dir() else args.docs.parent)).resolve()
    if args.root and not args.root.is_dir():
        print(f"blocked: --root {args.root} is not a folder")
        return 2
    minv = None
    if args.min_version:
        minv = parse_version(args.min_version)
        if minv is None:
            print(f"blocked: --min-version {args.min_version!r} is not a version like 3.0 or 2.4.1")
            return 2

    ignore, max_words = load_defaults()
    if args.max_words:
        max_words = args.max_words
    names = set()
    for sf in args.strings:
        try:
            names |= strings_from_file(sf)
        except ValueError as e:
            print(f"blocked: {e}")
            return 2
    for sd in args.source:
        if not sd.is_dir():
            print(f"blocked: --source {sd} is not a folder")
            return 2
    texts, nsrc = source_texts(args.source)
    if args.source and not texts:
        print(f"blocked: no readable source files in {', '.join(map(str, args.source))}")
        return 2
    have_names = bool(names or texts)

    print(f"articles: {len(articles)} under {args.docs}")
    if args.strings:
        print(f"ui strings: {len(names)} names from {', '.join(map(str, args.strings))}")
    if args.source:
        print(f"source: {nsrc} files searched in {', '.join(map(str, args.source))}")

    fails, unverified, info = [], [], []
    counts = dict(links=0, images=0, names=0, emphasis=0, external=0)
    name_cache = {}
    for art in articles:
        art = art.resolve()
        try:
            rel = art.relative_to(root)
        except ValueError:
            rel = art.name
        try:
            links, images, bold, _anchors, version = scan_article(art)
        except OSError as e:
            unverified.append(f"{rel}: could not read ({e})")
            continue
        for target, line in links:
            kind, path, frag = resolve(target, art, root)
            if kind == "skip":
                continue
            if kind == "external":
                counts["external"] += 1
                info.append(f"{rel}:{line}: web link not fetched: {target}")
                continue
            counts["links"] += 1
            if path is None:
                fails.append(f"{rel}:{line}: link {target} -> no such file")
            elif frag and path.is_file() and path.suffix.lower() in ARTICLE_EXT and frag not in anchors_of(path):
                where = "this article" if path == art else path.name
                fails.append(f"{rel}:{line}: link {target} -> no heading or id '#{frag}' in {where}")
        for src, line in images:
            kind, path, _ = resolve(src, art, root) if src.strip() else ("local", None, "")
            if kind == "skip":
                continue
            if kind == "external":
                counts["external"] += 1
                info.append(f"{rel}:{line}: web image not fetched: {src}")
                continue
            counts["images"] += 1
            if not src.strip():
                fails.append(f"{rel}:{line}: image with an empty src")
            elif path is None or not path.is_file():
                fails.append(f"{rel}:{line}: screenshot {src} -> no such file")
            elif path.stat().st_size == 0:
                fails.append(f"{rel}:{line}: screenshot {src} is an empty file")
        for raw, line in bold:
            raw = html.unescape(raw).strip()
            if not raw:
                continue
            if norm_name(raw) in ignore:
                continue
            if len(raw.split()) > max_words:
                counts["emphasis"] += 1
                continue
            for part in [p for p in MENU_SPLIT.split(raw) if p.strip()]:
                key = norm_name(part)
                if not key or key in ignore:
                    continue
                counts["names"] += 1
                if not have_names:
                    continue
                if key not in name_cache:
                    name_cache[key] = key in names or (bool(texts) and in_source(key, texts))
                if not name_cache[key]:
                    where = " or ".join(x for x, on in (("the strings file", names), ("the source", texts)) if on)
                    fails.append(f"{rel}:{line}: UI name \"{part.strip()}\" not found in {where}")
        if minv is not None:
            if version is None:
                unverified.append(f"{rel}: states no product version, so its age against {args.min_version} "
                                  f"was not checked")
            else:
                v = parse_version(version[0])
                if v is None:
                    unverified.append(f"{rel}:{version[1]}: version '{version[0]}' cannot be read")
                elif vcmp(v, minv) < 0:
                    fails.append(f"{rel}:{version[1]}: written for version {version[0]}, older than "
                                 f"{args.min_version}")

    print(f"checked: {counts['links']} internal links, {counts['images']} local screenshots, "
          f"{counts['names']} UI names" + (f", {counts['emphasis']} long bold runs skipped as emphasis"
                                          if counts["emphasis"] else ""))
    if counts["names"] and not have_names:
        unverified.append(f"{counts['names']} UI names were not checked: give --strings or --source")
    if minv is None:
        print("version: not checked (no --min-version given)")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in info:
        print(f"INFO {x}")
    print("note: names are matched against the strings or source given, not against the screen the article shows")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked")
        return 2
    print(f"RESULT pass: {len(articles)} article(s), links, screenshots"
          + (", UI names" if counts["names"] else "") + (", versions" if minv else "") + " check out")
    return 0


if __name__ == "__main__":
    sys.exit(main())
