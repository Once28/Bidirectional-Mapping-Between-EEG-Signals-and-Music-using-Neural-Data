#!/usr/bin/env python3
"""Check course material for five accessibility basics: alt text, captions, heading order, link text, table headers. Read-only.

  course_a11y_check.py course/                       a folder of .html, .md and media files
  course_a11y_check.py week1.html                    one page
  course_a11y_check.py course/ --json-out .mstack/a11y-report.json
  course_a11y_check.py course/ --rules my-rules.json

What it checks:
  alt        every <img> has an alt attribute (alt="" marks a decorative image and is accepted);
             every Markdown image ![...](...) has alt text; alt text that is only a file name fails;
             alt text that is a generic word ("image") or very long is a warning
  captions   every video file (.mp4, .mov, .webm ...) has a caption file beside it with the same name
             (lecture1.vtt, lecture1.en.srt) or a transcript whose name contains "transcript" (lecture1-transcript.txt)
             or that sits in a captions/ or transcripts/ folder next to it; empty caption files and .vtt or .srt files
             with no cues fail. An HTML <video> passes with a <track kind="captions|subtitles"> whose file exists.
             Videos on other hosts (YouTube, Vimeo, any http URL) cannot be checked offline: not verified.
  headings   per page: no empty heading, no skipped level going down (h2 straight to h4).
             No h1, more than one h1, or a page that starts below h1 are warnings.
  links      every link has text (or an aria-label, or an image with alt inside it); link text from the vague
             list ("click here", "read more", "here") fails; a bare URL as link text is a warning.
  tables     every HTML <table> has at least one non-empty <th> (role="presentation" tables are skipped);
             every Markdown table has a header row that is not empty.
Other documents (.pdf, .docx, .pptx ...) are not read; each is listed as not verified.

Rule data (phrase lists, extensions, the alt length limit, the WCAG 2.2 criteria each rule maps to) is in
references/a11y-rules.json; --rules FILE uses another file in the same shape. This checks a few WCAG 2.2
criteria by pattern; it is not a full accessibility audit and not legal advice on Section 508, the ADA or EN 301 549.

--json-out writes the findings to a NEW file; it refuses to overwrite one that exists.

Exit codes: 0 = pass, 1 = fail (a missing alt, a video with no captions, a skipped heading, a vague or empty link,
            a table with no header row), 2 = not verified (a video on another host, a document type it cannot read,
            a file that is not UTF-8) or blocked (no path, no course files, no rules file). The last line printed is
            the result.
"""
import argparse
import html.parser
import json
import pathlib
import re
import sys
from urllib.parse import urlparse, unquote

HERE = pathlib.Path(__file__).resolve().parent
RULES_FILE = HERE.parent / "references" / "a11y-rules.json"
PAGE_EXT = {".html": "html", ".htm": "html", ".md": "md", ".markdown": "md"}
SKIP_DIRS = {".git", "node_modules", ".mstack", "__pycache__", ".venv", "venv"}


def load_rules(path):
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    def val(key):
        if key not in data or "value" not in data[key]:
            raise KeyError(key)
        return data[key]["value"]
    rules = {
        "vague": {norm_text(x) for x in val("vague_link_text")},
        "generic": {norm_text(x) for x in val("generic_alt_text")},
        "max_alt": int(val("max_alt_length")),
        "video": {x.lower() for x in val("video_extensions")},
        "caption": {x.lower() for x in val("caption_extensions")},
        "transcript": {x.lower() for x in val("transcript_extensions")},
        "hosts": [x.lower() for x in val("embedded_video_hosts")],
        "other": {x.lower() for x in val("other_documents")},
        "wcag": data.get("wcag", {}).get("value", {}),
        "wcag_version": data.get("wcag", {}).get("version", "WCAG"),
        "verified": bool(data.get("verified", False)),
    }
    return rules


def norm_text(text):
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", str(text).lower())).strip()


def is_url(text):
    return bool(re.match(r"^(https?://|www\.)\S+$", text.strip(), re.I))


def is_remote(src):
    return bool(re.match(r"^(https?:)?//", src.strip(), re.I))


IMG_FILE = re.compile(r"^[\w\-. ()]+\.(png|jpe?g|gif|svg|webp|bmp|tiff?|heic|avif)$", re.I)


class Findings:
    def __init__(self, root):
        self.root = root
        self.fails, self.nv, self.warns, self.info = [], [], [], []
        self.counts = {k: [0, 0] for k in ("alt", "captions", "headings", "links", "tables")}

    def rel(self, path):
        try:
            return str(path.relative_to(self.root)) if self.root.is_dir() else path.name
        except ValueError:
            return str(path)

    def add(self, kind, rule, path, line, msg):
        where = self.rel(path) + (f":{line}" if line else "")
        getattr(self, kind).append({"rule": rule, "where": where, "message": msg})

    def tick(self, rule, ok):
        self.counts[rule][0] += 1
        if ok:
            self.counts[rule][1] += 1


class PageParser(html.parser.HTMLParser):
    """Collects images, links, headings, tables, videos and iframes with their line numbers."""

    def __init__(self, line_offset=0):
        super().__init__(convert_charrefs=True)
        self.off = line_offset
        self.images, self.links, self.headings, self.tables, self.videos, self.iframes = [], [], [], [], [], []
        self._link = self._heading = self._video = None
        self._tables, self._th = [], None
        self._skip = 0

    def line(self):
        return self.getpos()[0] + self.off

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v if v is not None else "") for k, v in attrs}
        if tag in ("script", "style"):
            self._skip += 1
            return
        if tag == "img":
            img = {"line": self.line(), "alt": a.get("alt"), "src": a.get("src", ""),
                   "hidden": a.get("aria-hidden", "").lower() == "true" or a.get("role", "").lower() in ("presentation", "none")}
            self.images.append(img)
            if self._link is not None:
                self._link["img_alts"].append(a.get("alt") or "")
        elif tag == "a" and "href" in a:
            self._link = {"line": self.line(), "href": a.get("href", ""), "text": [], "img_alts": [],
                          "label": a.get("aria-label", "").strip() or ("labelledby" if a.get("aria-labelledby") else "")}
        elif re.fullmatch(r"h[1-6]", tag):
            self._heading = {"line": self.line(), "level": int(tag[1]), "text": []}
        elif tag == "table":
            self._tables.append({"line": self.line(), "th": 0, "th_text": 0,
                                 "skip": a.get("role", "").lower() in ("presentation", "none")})
        elif tag == "th" and self._tables:
            self._tables[-1]["th"] += 1
            self._th = []
        elif tag == "video":
            self._video = {"line": self.line(), "srcs": [a["src"]] if a.get("src") else [], "tracks": []}
        elif tag == "source" and self._video is not None and a.get("src"):
            self._video["srcs"].append(a["src"])
        elif tag == "track" and self._video is not None:
            self._video["tracks"].append({"kind": (a.get("kind") or "subtitles").lower(), "src": a.get("src", "")})
        elif tag == "iframe":
            self.iframes.append({"line": self.line(), "src": a.get("src", "")})

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag in ("a", "th", "video") or re.fullmatch(r"h[1-6]", tag):
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag == "a" and self._link is not None:
            self._link["text"] = " ".join(self._link["text"]).strip()
            self.links.append(self._link)
            self._link = None
        elif re.fullmatch(r"h[1-6]", tag) and self._heading is not None:
            self._heading["text"] = " ".join(self._heading["text"]).strip()
            self.headings.append(self._heading)
            self._heading = None
        elif tag == "th" and self._th is not None and self._tables:
            if " ".join(self._th).strip():
                self._tables[-1]["th_text"] += 1
            self._th = None
        elif tag == "table" and self._tables:
            self.tables.append(self._tables.pop())
        elif tag == "video" and self._video is not None:
            self.videos.append(self._video)
            self._video = None

    def handle_data(self, data):
        if self._skip:
            return
        if self._link is not None:
            self._link["text"].append(data.strip())
        if self._heading is not None:
            self._heading["text"].append(data.strip())
        if self._th is not None:
            self._th.append(data.strip())

    def finish(self):
        self.close()
        while self._tables:
            self.tables.append(self._tables.pop())


MD_IMAGE = re.compile(r"!\[([^\]]*)\]\(\s*<?([^)\s>]*)>?(?:\s+[\"'][^\"']*[\"'])?\s*\)")
MD_REF_IMAGE = re.compile(r"!\[([^\]]*)\]\[[^\]]*\]")
MD_LINK = re.compile(r"(?<!!)\[((?:[^\[\]]|!\[[^\]]*\]\([^)]*\))*)\]\(\s*<?([^)\s>]*)>?(?:\s+[\"'][^\"']*[\"'])?\s*\)")
MD_AUTOLINK = re.compile(r"<(https?://[^>\s]+)>")
MD_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?[ \t]*#*[ \t]*$")
MD_DELIM = re.compile(r"^\s*\|?\s*:?-{1,}:?\s*(\|\s*:?-{1,}:?\s*)*\|?\s*$")


def strip_markdown(text):
    """Blank out front matter, fenced code and inline code, keeping line numbers."""
    lines = text.split("\n")
    out, fence = [], None
    start = 0
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() in ("---", "..."):
                start = i + 1
                break
    for i, ln in enumerate(lines):
        if i < start:
            out.append("")
            continue
        m = re.match(r"^\s{0,3}(`{3,}|~{3,})", ln)
        if fence:
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence):
                fence = None
            out.append("")
            continue
        if m:
            fence = m.group(1)
            out.append("")
            continue
        if re.match(r"^( {4}|\t)", ln) and (not out or not out[-1].strip()):
            out.append("")
            continue
        out.append(re.sub(r"`+[^`]*`+", lambda x: " " * len(x.group(0)), ln))
    return out


def split_row(line):
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def parse_markdown(text):
    lines = strip_markdown(text)
    found = {"images": [], "links": [], "headings": [], "tables": [], "videos": [], "iframes": []}
    for i, ln in enumerate(lines, 1):
        for m in MD_IMAGE.finditer(ln):
            found["images"].append({"line": i, "alt": m.group(1).strip(), "src": m.group(2), "md": True, "hidden": False})
        for m in MD_REF_IMAGE.finditer(ln):
            found["images"].append({"line": i, "alt": m.group(1).strip(), "src": "", "md": True, "hidden": False})
        for m in MD_LINK.finditer(ln):
            inner = m.group(1)
            alts = [x.group(1) for x in MD_IMAGE.finditer(inner)]
            text = MD_IMAGE.sub("", inner)
            text = re.sub(r"[*_~]+", "", text).strip()
            found["links"].append({"line": i, "href": m.group(2), "text": text, "img_alts": alts, "label": ""})
        for m in MD_AUTOLINK.finditer(ln):
            found["links"].append({"line": i, "href": m.group(1), "text": m.group(1), "img_alts": [], "label": ""})
        h = MD_HEADING.match(ln)
        if h:
            found["headings"].append({"line": i, "level": len(h.group(1)), "text": (h.group(2) or "").strip()})
        elif i < len(lines) and ln.strip() and not ln.lstrip().startswith(("-", "*", "+", "|", ">")):
            nxt = lines[i]
            if re.match(r"^ {0,3}=+\s*$", nxt):
                found["headings"].append({"line": i, "level": 1, "text": ln.strip()})
            elif re.match(r"^ {0,3}-{2,}\s*$", nxt) and not (i >= 2 and lines[i - 2].strip() and "|" in ln):
                found["headings"].append({"line": i, "level": 2, "text": ln.strip()})
        if "|" in ln and i < len(lines) and MD_DELIM.match(lines[i]) and "-" in lines[i]:
            head = split_row(ln)
            delim = split_row(lines[i])
            if len(head) == len(delim):
                found["tables"].append({"line": i, "th": len(head), "th_text": sum(1 for c in head if c), "skip": False,
                                        "md": True})
    # raw HTML inside the Markdown
    p = PageParser()
    p.feed("\n".join(lines))
    p.finish()
    for key in found:
        found[key].extend(getattr(p, key))
        found[key].sort(key=lambda x: x["line"])
    return found


def parse_html(text):
    p = PageParser()
    p.feed(text)
    p.finish()
    return {k: getattr(p, k) for k in ("images", "links", "headings", "tables", "videos", "iframes")}


def caption_files(video, rules):
    """Caption and transcript files beside a video file."""
    stem = video.stem.lower()
    found = []
    places = [video.parent] + [video.parent / d for d in ("captions", "subtitles", "transcripts", "transcript")]
    for d in places:
        if not d.is_dir():
            continue
        in_named = d != video.parent
        for f in d.iterdir():
            if not f.is_file() or f == video:
                continue
            name, ext = f.name.lower(), f.suffix.lower()
            base = name[: -len(ext)] if ext else name
            same = base == stem or base.startswith(stem + ".") or base.startswith(stem + "-") or \
                base.startswith(stem + "_") or base.startswith(stem + " ")
            if not same:
                continue
            if ext in rules["caption"]:
                found.append(("caption", f))
            elif ext in rules["transcript"] and ("transcript" in base[len(stem):] or
                                                (in_named and d.name.startswith("transcript"))):
                found.append(("transcript", f))
    return found


def caption_problem(kind, f):
    """None if the caption or transcript file has content, else why not."""
    try:
        if f.stat().st_size == 0:
            return "is empty"
        if kind == "caption" and f.suffix.lower() in (".vtt", ".srt"):
            text = f.read_text(encoding="utf-8-sig", errors="replace")
            if f.suffix.lower() == ".vtt" and not text.lstrip().startswith("WEBVTT"):
                return "does not start with WEBVTT"
            if "-->" not in text:
                return "has no cues (no 'start --> end' lines)"
        elif kind == "transcript" and f.suffix.lower() in (".txt", ".md", ".html", ".htm"):
            if not f.read_text(encoding="utf-8-sig", errors="replace").strip():
                return "has no text"
    except OSError as exc:
        return f"cannot be read ({exc.strerror})"
    return None


def check_video_file(video, rules, out, seen_ok):
    caps = caption_files(video, rules)
    good, bad = [], []
    for kind, f in caps:
        why = caption_problem(kind, f)
        (bad if why else good).append((kind, f, why))
    ok = bool(good)
    out.tick("captions", ok)
    if ok:
        seen_ok.add(video.resolve())
        out.info.append({"rule": "captions", "where": out.rel(video),
                         "message": "has " + ", ".join(f"{k} {out.rel(f)}" for k, f, _ in good)})
    for kind, f, why in bad:
        out.add("fails", "captions", f, None, f"{kind} file for {video.name} {why}")
    if not caps:
        out.add("fails", "captions", video, None,
                f"no caption file ({video.stem}.vtt or .srt) or transcript ({video.stem}-transcript.txt) beside it")
    elif not ok and not bad:
        out.add("fails", "captions", video, None, "no usable caption or transcript file")
    return ok


def check_page(path, kind, rules, out, scanned_videos, seen_ok):
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        out.add("nv", "page", path, None, "not UTF-8 text; the page was not checked")
        return
    except OSError as exc:
        out.add("nv", "page", path, None, f"cannot be read ({exc.strerror})")
        return
    found = parse_markdown(text) if kind == "md" else parse_html(text)

    for img in found["images"]:
        alt, src = img["alt"], img.get("src", "")
        name = src.rsplit("/", 1)[-1] if src else "image"
        if img.get("hidden") and not img.get("md"):
            out.tick("alt", True)
            continue
        if alt is None:
            out.tick("alt", False)
            out.add("fails", "alt", path, img["line"], f'<img src="{src}"> has no alt attribute')
            continue
        a = alt.strip()
        if a == "" and img.get("md"):
            out.tick("alt", False)
            out.add("fails", "alt", path, img["line"], f"image {name} has empty alt text ![](...)")
            continue
        if a == "":
            out.tick("alt", True)
            out.info.append({"rule": "alt", "where": f"{out.rel(path)}:{img['line']}",
                             "message": f'{name} has alt="" (decorative); confirm it carries no information'})
            continue
        if IMG_FILE.match(a) or (src and a.lower() == unquote(name).lower()):
            out.tick("alt", False)
            out.add("fails", "alt", path, img["line"], f'alt text of {name} is only a file name: "{a}"')
            continue
        out.tick("alt", True)
        if norm_text(a) in rules["generic"]:
            out.add("warns", "alt", path, img["line"], f'alt text of {name} is the generic word "{a}"; say what it shows')
        elif len(a) > rules["max_alt"]:
            out.add("warns", "alt", path, img["line"],
                    f"alt text of {name} is {len(a)} characters (over {rules['max_alt']}); put the detail in the page")

    for ln in found["links"]:
        text = ln["text"].strip()
        alts = [x.strip() for x in ln["img_alts"] if x and x.strip()]
        label = ln["label"]
        if not text and not alts and not label:
            out.tick("links", False)
            out.add("fails", "links", path, ln["line"], f'link to {ln["href"] or "(no href)"} has no text')
            continue
        shown = label if label and label != "labelledby" else (text or " ".join(alts))
        if label:
            out.tick("links", True)
            continue
        if norm_text(shown) in rules["vague"]:
            out.tick("links", False)
            out.add("fails", "links", path, ln["line"], f'link text "{shown}" does not say where it goes ({ln["href"]})')
            continue
        out.tick("links", True)
        if is_url(shown):
            out.add("warns", "links", path, ln["line"], f"link text is a bare URL: {shown}")

    heads = found["headings"]
    if not heads:
        out.add("warns", "headings", path, None, "no headings")
    else:
        h1 = [h for h in heads if h["level"] == 1]
        if not h1:
            out.add("warns", "headings", path, heads[0]["line"], f"no h1; the page starts at h{heads[0]['level']}")
        elif len(h1) > 1:
            out.add("warns", "headings", path, h1[1]["line"], f"{len(h1)} h1 headings")
        prev = None
        for h in heads:
            ok = True
            if not h["text"]:
                ok = False
                out.add("fails", "headings", path, h["line"], f"empty h{h['level']} heading")
            if prev is not None and h["level"] > prev["level"] + 1:
                ok = False
                out.add("fails", "headings", path, h["line"],
                        f"h{prev['level']} \"{prev['text']}\" jumps to h{h['level']} \"{h['text']}\", "
                        f"skipping h{prev['level'] + 1}")
            out.tick("headings", ok)
            prev = h

    for t in found["tables"]:
        if t["skip"]:
            out.info.append({"rule": "tables", "where": f"{out.rel(path)}:{t['line']}",
                             "message": "layout table (role=presentation) skipped"})
            continue
        if t.get("md"):
            ok = t["th_text"] > 0
            out.tick("tables", ok)
            if not ok:
                out.add("fails", "tables", path, t["line"], "Markdown table header row is empty")
            continue
        if t["th"] == 0:
            out.tick("tables", False)
            out.add("fails", "tables", path, t["line"], "table has no header cells (<th>)")
        elif t["th_text"] == 0:
            out.tick("tables", False)
            out.add("fails", "tables", path, t["line"], "table header cells (<th>) are all empty")
        else:
            out.tick("tables", True)

    def remote_video(src, line, how):
        host = (urlparse(src if "//" in src else "//" + src).hostname or src).lower()
        out.add("nv", "captions", path, line, f"{how} on {host}: captions cannot be checked offline; check them on the host")

    for v in found["videos"]:
        tracks = [t for t in v["tracks"] if t["kind"] in ("captions", "subtitles")]
        good_track = False
        for t in tracks:
            if is_remote(t["src"]):
                out.add("nv", "captions", path, v["line"], f"caption track {t['src']} is on another host")
                good_track = None
                continue
            f = (path.parent / unquote(t["src"].split("#")[0].split("?")[0])).resolve()
            if not t["src"] or not f.is_file():
                out.add("fails", "captions", path, v["line"], f"<track> file {t['src'] or '(no src)'} not found")
                continue
            why = caption_problem("caption", f)
            if why:
                out.add("fails", "captions", path, v["line"], f"<track> file {t['src']} {why}")
            elif good_track is not None:
                good_track = True
        local = [s for s in v["srcs"] if not is_remote(s)]
        f = (path.parent / unquote(local[0].split("#")[0].split("?")[0])).resolve() if local else None
        if good_track:
            if f is None or f not in scanned_videos:
                out.tick("captions", True)  # a video file in the folder is counted once, as a file
            continue
        if good_track is None:
            continue
        if f is None:
            if v["srcs"]:
                remote_video(v["srcs"][0], v["line"], "<video>")
            else:
                out.add("nv", "captions", path, v["line"], "<video> has no src to check")
            continue
        if not f.is_file():
            out.add("nv", "captions", path, v["line"], f"<video> source {local[0]} not found; captions not checked")
            continue
        if f not in scanned_videos:
            scanned_videos.add(f)
            check_video_file(f, rules, out, seen_ok)  # a file outside the folder: checked here, once
        if f in seen_ok:
            out.add("warns", "captions", path, v["line"],
                    f"{local[0]} has a caption or transcript file, but this <video> has no captions <track>")
        # a video file with no captions is reported once, as a FAIL on the file

    for fr in found["iframes"]:
        src = fr["src"]
        host = (urlparse(src if "//" in src else "//" + src).hostname or "").lower()
        if any(host == h or host.endswith("." + h) for h in rules["hosts"]):
            remote_video(src, fr["line"], "embedded video")

    for ln in found["links"]:
        href = ln["href"]
        ext = pathlib.PurePosixPath(urlparse(href).path).suffix.lower()
        if ext not in rules["video"]:
            continue
        if is_remote(href):
            remote_video(href, ln["line"], "linked video")
            continue
        f = (path.parent / unquote(href.split("#")[0].split("?")[0])).resolve()
        if not f.is_file():
            out.add("nv", "captions", path, ln["line"], f"linked video {href} not found; captions not checked")
        elif f not in scanned_videos and f not in seen_ok:
            check_video_file(f, rules, out, seen_ok)
            scanned_videos.add(f)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path", type=pathlib.Path, help="a course folder, or one .html or .md file")
    ap.add_argument("--rules", type=pathlib.Path, default=RULES_FILE, help="rule data in the shape of references/a11y-rules.json")
    ap.add_argument("--json-out", type=pathlib.Path, help="write findings to this NEW file (refuses to overwrite)")
    args = ap.parse_args()

    if not args.path.exists():
        print(f"blocked: {args.path} does not exist")
        return 2
    try:
        rules = load_rules(args.rules)
    except (OSError, ValueError, KeyError) as exc:
        print(f"blocked: rules file {args.rules} cannot be used ({exc})")
        return 2
    if args.json_out and args.json_out.exists():
        print(f"blocked: {args.json_out} exists; give a new file name for --json-out")
        return 2

    root = args.path.resolve()
    files = [root] if root.is_file() else sorted(
        p for p in root.rglob("*") if p.is_file() and not any(part in SKIP_DIRS or part.startswith(".")
                                                              for part in p.relative_to(root).parts[:-1]))
    pages = [p for p in files if p.suffix.lower() in PAGE_EXT]
    videos = [p for p in files if p.suffix.lower() in rules["video"]]
    others = [p for p in files if p.suffix.lower() in rules["other"]]
    if root.is_file() and not pages and not videos:
        print(f"blocked: {root.name} is not an .html, .md or video file")
        return 2
    if not pages and not videos:
        print(f"blocked: no .html, .md or video files under {args.path}"
              + (f" (found {len(others)} other documents this script does not read)" if others else ""))
        return 2

    out = Findings(root)
    print(f"checking {len(pages)} page(s) and {len(videos)} video file(s) under {args.path}")
    if not rules["verified"]:
        print("note: rule data in the rules file is unverified example data (verified: false); "
              "replace the phrase lists with your own")
    seen_ok, scanned = set(), {v.resolve() for v in videos}
    for v in videos:
        check_video_file(v, rules, out, seen_ok)
    for p in pages:
        check_page(p, PAGE_EXT[p.suffix.lower()], rules, out, scanned, seen_ok)
    for o in others:
        out.add("nv", "other", o, None, f"{o.suffix.lower()} is not read; check it in its own tool")

    labels = {"alt": "images with alt text", "captions": "videos with captions or a transcript",
              "headings": "headings in order", "links": "links with descriptive text", "tables": "tables with a header row"}
    for rule, (n, ok) in out.counts.items():
        crit = rules["wcag"].get(rule, "")
        print(f"  {rule:9} {ok} of {n} {labels[rule]}" + (f"  [{rules['wcag_version']} {crit}]" if crit else ""))
    for x in out.fails:
        print(f"FAIL {x['where']} [{x['rule']}] {x['message']}")
    for x in out.nv:
        print(f"NOT VERIFIED {x['where']} [{x['rule']}] {x['message']}")
    for x in out.warns:
        print(f"WARN {x['where']} [{x['rule']}] {x['message']}")
    for x in out.info:
        print(f"INFO {x['where']} [{x['rule']}] {x['message']}")
    print(f"note: checks five {rules['wcag_version']} basics by pattern; it is not a full audit, does not judge whether "
          "alt text or captions are accurate, and is not legal advice")

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(args.json_out, "x", encoding="utf-8") as fh:
                json.dump({"path": str(args.path), "counts": out.counts, "fail": out.fails, "not_verified": out.nv,
                           "warn": out.warns, "info": out.info}, fh, indent=2)
            print(f"wrote {args.json_out}")
        except FileExistsError:
            print(f"blocked: {args.json_out} exists; give a new file name for --json-out")
            return 2

    if out.fails:
        print(f"RESULT fail: {len(out.fails)} problem(s)" + (f", {len(out.nv)} not verified" if out.nv else ""))
        return 1
    if out.nv:
        print(f"RESULT not verified: {len(out.nv)} item(s) could not be checked; they are not a pass")
        return 2
    print(f"RESULT pass: {len(pages)} page(s) and {len(videos)} video file(s); alt text, captions, headings, "
          "link text and table headers check out")
    return 0


if __name__ == "__main__":
    sys.exit(main())
