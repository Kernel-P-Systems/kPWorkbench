"""Harvest kP-Lingua models, tests and examples into data/harvest.jsonl.

Sources (--sources, comma separated; default is all):
  local     working tree of this repo (.kpl/.kplt files, plus string literals in *Tests.cs)
  git       every blob reachable from any local ref, i.e. deleted and older versions too
  archives  .zip/.tar/.tgz (and .7z if py7zr is installed) found in the working tree, nested
  github    mirror clones of the upstream repo, its wiki and forks; with GITHUB_TOKEN also
            repositories found by code search for extension:kpl / extension:kplt
  zenodo    open Zenodo records that mention kP-Lingua / kPWorkbench / kernel P systems
  articles  open-access PDFs found through Semantic Scholar (needs pypdf; S2_API_KEY optional)
  urls      pages, files or PDFs given with --url / --urls-file

Models mined out of PDFs and HTML are marked confidence "low" and must be validated with kpw.
Downloads are cached in data/cache, so reruns are cheap.

Usage: python harvest.py [--sources local,git] [--url URL ...] [--urls-file FILE]
"""
import argparse
import hashlib
import importlib.util
import io
import json
import logging
import os
import re
import subprocess
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from html.parser import HTMLParser
from pathlib import Path

HERE = Path(__file__).parent
REPO = HERE.parents[1]
DATA = HERE / "data"
CACHE = DATA / "cache"
OUT = DATA / "harvest.jsonl"

KPL_EXT = (".kpl", ".kplt")
ARCHIVE_EXT = (".zip", ".tar", ".tar.gz", ".tgz", ".7z")
SKIP_DIRS = {"bin", "obj", "node_modules", ".git"}
MAX_BYTES = 50_000_000
UA = "kPLLM-harvest/1.0"
WEB_ORIGINS = {"zenodo", "article", "url"}

TEMPLATE_RE = re.compile(r"#define|#include|\$[^$\n]+\$|@[^@\n]+:[^@\n]+@")
TYPE_RE = re.compile(r"\btype\s+\w+\s*\{")
INSTANCE_RE = re.compile(r"^\s*(\w+\s*)?\{[^{}]*\}\s*\(\s*\w+\s*\)")
LINK_RE = re.compile(r"^\s*[\w*()]+(\s+-\s+[\w*()]+)+\s*\.\s*$")
VERBATIM_RE = re.compile(r'@"((?:[^"]|"")*)"')
RELEVANT_RE = re.compile(r"kP[\s-]?lingua|kPWorkbench|kernel P[\s-]?systems?", re.I)
PDF_TEXT_FIXES = str.maketrans({"\u2192": "->", "\ufb01": "fi", "\ufb02": "fl", "\u2212": "-", "\u2013": "-"})

HAS_PYPDF = importlib.util.find_spec("pypdf") is not None
REFRESH = False
logging.getLogger("pypdf").setLevel(logging.ERROR)
_warned = set()


def warn(msg):
    if msg not in _warned:
        _warned.add(msg)
        print(f"  warning: {msg}")


def decode(data: bytes) -> str:
    return data.decode("utf-8-sig", errors="replace").replace("\r\n", "\n").replace("\r", "\n")


def cand(code, origin, location, explicit=False, fragment=False, confidence="high", **meta):
    return {"code": code.strip(), "origin": origin, "location": location, "explicit": explicit,
            "fragment": fragment, "confidence": confidence, "meta": meta}


# ---------- http ----------

def fetch(url, headers=None, cache=True, refresh=False):
    if not url.startswith(("http://", "https://")):
        warn(f"refusing non-http url {url}")
        return None
    path = CACHE / hashlib.sha1(url.encode()).hexdigest()
    if cache and not refresh and path.exists():
        return path.read_bytes()
    req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = resp.read(MAX_BYTES + 1)
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504):
                time.sleep(5 * 2 ** attempt)
                continue
            warn(f"{url}: HTTP {e.code}")
            return None
        except (urllib.error.URLError, TimeoutError) as e:
            warn(f"{url}: {e}")
            time.sleep(2 * (attempt + 1))
            continue
        if len(data) > MAX_BYTES:
            warn(f"{url}: larger than {MAX_BYTES} bytes, skipped")
            return None
        if cache:
            CACHE.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        time.sleep(1)
        return data
    warn(f"{url}: gave up after retries")
    return None


# ---------- files, archives, PDFs ----------

def handle_file(name, data, origin, location, meta, depth=0):
    low = name.lower()
    if low.endswith(KPL_EXT):
        yield cand(decode(data), origin, location, explicit=True, **meta)
    elif low.endswith(ARCHIVE_EXT) and depth < 3:
        yield from walk_archive(data, low, origin, location, meta, depth + 1)
    elif low.endswith(".pdf"):
        yield from mine_pdf(data, origin, location, meta)


def walk_archive(data, low, origin, location, meta, depth):
    try:
        if low.endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                for info in z.infolist():
                    if not info.is_dir() and info.file_size <= MAX_BYTES:
                        yield from handle_file(info.filename, z.read(info), origin,
                                               f"{location}!{info.filename}", meta, depth)
        elif low.endswith((".tar", ".tar.gz", ".tgz")):
            with tarfile.open(fileobj=io.BytesIO(data)) as t:
                for m in t:
                    if m.isfile() and m.size <= MAX_BYTES:
                        yield from handle_file(m.name, t.extractfile(m).read(), origin,
                                               f"{location}!{m.name}", meta, depth)
        elif low.endswith(".7z"):
            if importlib.util.find_spec("py7zr") is None:
                warn("py7zr not installed, .7z archives skipped")
                return
            import py7zr
            with py7zr.SevenZipFile(io.BytesIO(data)) as z:
                for name, bio in z.readall().items():
                    yield from handle_file(name, bio.read(), origin, f"{location}!{name}", meta, depth)
    except (zipfile.BadZipFile, tarfile.TarError, OSError, ValueError) as e:
        warn(f"{location}: unreadable archive ({e})")


def mine_pdf(data, origin, location, meta):
    if not HAS_PYPDF:
        warn("pypdf not installed, PDFs skipped")
        return
    from pypdf import PdfReader
    try:
        text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)
    except Exception as e:  # pypdf raises many types on malformed input
        warn(f"{location}: unreadable PDF ({e})")
        return
    yield from mine_text(re.sub(r"([<>])\s+=", r"\1=", re.sub(r"-\s+>", "->", text)), origin, location, meta)


def mine_text(text, origin, location, meta, max_gap=15):
    """Pull type blocks, instance lines and link lines out of running text."""
    segment, depth, gap = [], 0, 0

    def flush():
        code = "\n".join(segment).strip()
        if TYPE_RE.search(code) and "->" in code:
            has_system = any(INSTANCE_RE.match(l) for l in segment)
            return cand(code, origin, location, fragment=not has_system, confidence="low", **meta)

    for line in text.translate(PDF_TEXT_FIXES).split("\n"):
        starts_type = depth == 0 and TYPE_RE.search(line)
        top_level_item = depth == 0 and (INSTANCE_RE.match(line) or LINK_RE.match(line))
        if depth > 0 or starts_type or top_level_item:
            if segment and gap > max_gap:
                c = flush()
                segment.clear()
                if c:
                    yield c
            segment.append(line)
            gap = 0
            if depth > 0 or starts_type:
                depth = max(0, depth + line.count("{") - line.count("}"))
        else:
            gap += 1
    c = flush()
    if c:
        yield c


class _Html(HTMLParser):
    def __init__(self):
        super().__init__()
        self.blocks, self.links, self._buf, self._depth = [], [], [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("pre", "code"):
            self._depth += 1
        elif tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)

    def handle_endtag(self, tag):
        if tag in ("pre", "code") and self._depth:
            self._depth -= 1
            if not self._depth:
                self.blocks.append("".join(self._buf))
                self._buf.clear()

    def handle_data(self, data):
        if self._depth:
            self._buf.append(data)


# ---------- git ----------

def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True).stdout


def src_git(repo=REPO, origin="git"):
    try:
        listing = git(repo, "rev-list", "--all", "--objects").decode(errors="replace")
        seen = set()
        for line in listing.splitlines():
            sha, _, path = line.partition(" ")
            if path.lower().endswith(KPL_EXT) and sha not in seen:
                seen.add(sha)
                yield cand(decode(git(repo, "cat-file", "blob", sha)), origin, f"{path}@{sha[:10]}", explicit=True)
    except subprocess.CalledProcessError as e:
        warn(f"git failed in {repo}: {e.stderr.decode(errors='replace').strip()}")


# ---------- sources ----------

def src_local():
    for root, dirs, files in os.walk(REPO):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and Path(root, d) != DATA]
        for name in files:
            path = Path(root, name)
            rel = path.relative_to(REPO).as_posix()
            if name.lower().endswith(KPL_EXT):
                yield cand(decode(path.read_bytes()), "local", rel, explicit=True)
            elif name.endswith("Tests.cs"):
                for m in VERBATIM_RE.finditer(decode(path.read_bytes())):
                    snippet = m.group(1).replace('""', '"')
                    if "->" in snippet:
                        yield cand(snippet, "local", rel, fragment=True, kind="test")


def src_archives():
    for root, dirs, files in os.walk(REPO):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and Path(root, d) != DATA]
        for name in files:
            if name.lower().endswith(ARCHIVE_EXT):
                path = Path(root, name)
                if path.stat().st_size <= MAX_BYTES:
                    yield from walk_archive(path.read_bytes(), name.lower(), "archive",
                                            path.relative_to(REPO).as_posix(), {}, 1)


def mirror(url, name):
    dest = CACHE / "repos" / f"{name}.git"
    try:
        if dest.exists():
            git(dest, "remote", "update", "--prune")
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["git", "clone", "--mirror", "--quiet", url, str(dest)], capture_output=True, check=True)
    except subprocess.CalledProcessError as e:
        warn(f"cannot mirror {url}: {e.stderr.decode(errors='replace').strip()}")
        return None
    return dest


def src_github():
    owner_repo = "Kernel-P-Systems/kPWorkbench"
    repos = {owner_repo.replace("/", "__"): f"https://github.com/{owner_repo}.git",
             "kPWorkbench.wiki": f"https://github.com/{owner_repo}.wiki.git"}
    headers = {"Accept": "application/vnd.github+json"}
    forks = fetch(f"https://api.github.com/repos/{owner_repo}/forks?per_page=100", headers, refresh=REFRESH)
    for fork in json.loads(forks) if forks else []:
        repos[fork["full_name"].replace("/", "__")] = fork["clone_url"]

    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
        for q in ("extension:kpl", "extension:kplt"):
            for page in (1, 2, 3):
                raw = fetch("https://api.github.com/search/code?" + urllib.parse.urlencode(
                    {"q": q, "per_page": 100, "page": page}), headers, refresh=REFRESH)
                items = json.loads(raw).get("items", []) if raw else []
                for item in items:
                    full = item["repository"]["full_name"]
                    repos.setdefault(full.replace("/", "__"), f"https://github.com/{full}.git")
                time.sleep(7)  # code search allows about 10 requests per minute
                if len(items) < 100:
                    break
    else:
        warn("GITHUB_TOKEN not set: GitHub code search skipped")

    for name, url in repos.items():
        dest = mirror(url, name)
        if dest:
            yield from src_git(dest, f"github:{name}")


def src_zenodo(max_pages=4):
    seen = set()
    for q in ('"kP-Lingua"', '"kPWorkbench"', '"kernel P system"', '"kernel P systems"'):
        for page in range(1, max_pages + 1):
            raw = fetch("https://zenodo.org/api/records?" + urllib.parse.urlencode(
                {"q": q, "size": 25, "page": page}), refresh=REFRESH)
            hits = json.loads(raw)["hits"]["hits"] if raw else []
            for rec in hits:
                md = rec.get("metadata", {})
                text = " ".join([md.get("title", ""), md.get("description", ""), " ".join(md.get("keywords", []))])
                if rec["id"] in seen or md.get("access_right") != "open" or not RELEVANT_RE.search(text):
                    continue
                seen.add(rec["id"])
                meta = {"doi": rec.get("doi"), "license": (md.get("license") or {}).get("id"), "title": md.get("title")}
                for f in rec.get("files", []):
                    key = f["key"]
                    if key.lower().endswith(KPL_EXT + ARCHIVE_EXT + (".pdf",)) and f["size"] <= MAX_BYTES:
                        data = fetch(f["links"]["self"])
                        if data:
                            yield from handle_file(key, data, "zenodo", f"{rec['links']['self_html']}#{key}", meta)
            if len(hits) < 25:
                break


def src_articles():
    if not HAS_PYPDF:
        warn("pypdf not installed, articles skipped")
        return
    headers = {"x-api-key": os.environ["S2_API_KEY"]} if os.environ.get("S2_API_KEY") else {}
    seen = set()
    for q in ("kP-Lingua", "kPWorkbench", "kernel P systems", "kernel P systems verification"):
        for offset in (0, 100, 200):
            raw = fetch("https://api.semanticscholar.org/graph/v1/paper/search?" + urllib.parse.urlencode(
                {"query": q, "offset": offset, "limit": 100,
                 "fields": "title,year,externalIds,openAccessPdf"}), headers, refresh=REFRESH)
            result = json.loads(raw) if raw else {}
            for paper in result.get("data", []):
                pdf = (paper.get("openAccessPdf") or {}).get("url")
                if not pdf or paper["paperId"] in seen:
                    continue
                seen.add(paper["paperId"])
                body = fetch(pdf)
                if body and body.startswith(b"%PDF"):
                    meta = {"title": paper.get("title"), "year": paper.get("year"),
                            "doi": (paper.get("externalIds") or {}).get("DOI")}
                    yield from mine_pdf(body, "article", pdf, meta)
            if offset + 100 >= result.get("total", 0):
                break


def src_urls(urls):
    for url in urls:
        data = fetch(url)
        if not data:
            continue
        path = urllib.parse.urlparse(url).path
        if path.lower().endswith(KPL_EXT + ARCHIVE_EXT + (".pdf",)) or data.startswith(b"%PDF"):
            yield from handle_file(path if not data.startswith(b"%PDF") else "x.pdf", data, "url", url, {})
            continue
        page = _Html()
        page.feed(decode(data))
        for block in page.blocks:
            if TYPE_RE.search(block) and "->" in block:
                yield cand(block, "url", url, fragment=not any(INSTANCE_RE.match(l) for l in block.split("\n")),
                           confidence="low")
        for href in page.links:
            target = urllib.parse.urljoin(url, href)
            if urllib.parse.urlparse(target).path.lower().endswith(KPL_EXT + ARCHIVE_EXT):
                body = fetch(target)
                if body:
                    yield from handle_file(urllib.parse.urlparse(target).path, body, "url", target, {})


# ---------- merge ----------

def classify(origin, location, meta):
    if meta.get("kind"):
        return meta["kind"]
    if origin in WEB_ORIGINS:
        return "example"
    if re.search(r"test", location, re.I):
        return "test"
    if re.search(r"resources|example|experiment|sample|demo|_wiki", location, re.I):
        return "example"
    return "model"


def describe(location):
    name = re.split(r"[!#]", location)[-1].split("@")[0]
    p = Path(urllib.parse.urlparse(name).path or name)
    return p.stem, p.parent.name


def main():
    sources = {"local": src_local, "git": src_git, "archives": src_archives, "github": src_github,
               "zenodo": src_zenodo, "articles": src_articles}
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", default=",".join([*sources, "urls"]))
    ap.add_argument("--url", action="append", default=[])
    ap.add_argument("--urls-file", type=Path)
    ap.add_argument("--refresh", action="store_true", help="re-query search APIs instead of using cached responses")
    ap.add_argument("--fresh", action="store_true", help="ignore the existing harvest.jsonl instead of merging into it")
    args = ap.parse_args()
    global REFRESH
    REFRESH = args.refresh

    urls = list(args.url)
    if args.urls_file:
        urls += [l.strip() for l in args.urls_file.read_text(encoding="utf-8").splitlines()
                 if l.strip() and not l.startswith("#")]
    sources["urls"] = lambda: src_urls(urls)

    records = {}
    if OUT.exists() and not args.fresh:
        for line in OUT.read_text(encoding="utf-8").splitlines():
            old = json.loads(line)
            records[old["id"]] = old
    for name in args.sources.split(","):
        before = len(records)
        print(f"[{name}]")
        for c in sources[name]():
            code = c["code"]
            if len(code) < 3 or not (c["explicit"] or "->" in code):
                continue
            key = hashlib.sha256(re.sub(r"\s+", "", code).encode()).hexdigest()[:12]
            title, folder = describe(c["location"])
            rec = records.setdefault(key, {
                "id": key, "dialect": "kplt" if TEMPLATE_RE.search(code) else "kpl",
                "title": c["meta"].get("title") or title, "folder": folder, "code": code,
                "kind": classify(c["origin"], c["location"], c["meta"]),
                "fragment": c["fragment"], "confidence": c["confidence"], "origins": []})
            rec["fragment"] &= c["fragment"]
            if c["confidence"] == "high":
                rec["confidence"] = "high"
            origin = {"origin": c["origin"], "location": c["location"],
                      **{k: v for k, v in c["meta"].items() if v and k != "kind"}}
            if origin not in rec["origins"]:
                rec["origins"].append(origin)
        print(f"  +{len(records) - before} new distinct")

    DATA.mkdir(exist_ok=True)
    ordered = sorted(records.values(), key=lambda r: (r["kind"], r["title"].lower()))
    OUT.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in ordered), encoding="utf-8")
    print(f"{len(ordered)} distinct records -> {OUT}")
    for field in ("kind", "confidence", "dialect", "fragment"):
        counts = {}
        for r in ordered:
            counts[r[field]] = counts.get(r[field], 0) + 1
        print(f"  {field}: {counts}")


if __name__ == "__main__":
    main()
