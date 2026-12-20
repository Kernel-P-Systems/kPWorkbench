"""Collect SNP (spiking neural P system) sources, translate them with kPWorkbench's own toolchain and validate the result.

Every source (.pli, .snapse, UPSimulator .txt, kPWorkbench .xml) goes through SpikingNeuralPreprocessing to the intermediate
XML and then to kP-Lingua, which is checked with kpw. Representations that give the same kP-Lingua, or share a name,
are grouped into one system. Output: data/snp/systems.jsonl.

Usage: python snp_collect.py [--extra PATH ...]
Build the translator first: dotnet build src/SpikingNeuralPreprocessing/SpikingNeuralPreprocessing.csproj
"""
import argparse
import concurrent.futures
import difflib
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

import validate
from harvest import TEMPLATE_RE

HERE = Path(__file__).parent
REPO = HERE.parents[1]
ROOTS = [REPO / "resources" / "Spiking Neural P Systems", REPO / "resources" / "Spiking Neural P Systems article"]
SNP_DLL = REPO / "src" / "SpikingNeuralPreprocessing" / "bin" / "Debug" / "net8.0" / "SpikingNeuralPreprocessing.dll"
OUT = HERE / "data" / "snp" / "systems.jsonl"
RECORDS = HERE / "data" / "snp" / "records.jsonl"
GENERIC_STEMS = {"snpplingua", "snpsnapse", "snpupsimulator", "snp", "target"}


def detect_format(path, text):
    ext = path.suffix.lower()
    if ext == ".pli" and "spiking_psystems" in text:
        return "pli"
    if ext == ".snapse" and re.search(r"neurons\s*=\s*\[", text):
        return "snapse"
    if ext == ".txt" and re.match(r"\s*Environment\s*\{", text):
        return "up"
    if ext == ".xml":
        root = re.search(r"<\s*([A-Za-z]\w*)", text[text.find("?>") + 2:] if "?>" in text else text)
        if root and root.group(1) == "snpSystem":
            return "xml"
        if root and root.group(1) == "SpikingNeuralSystem":
            return "legacy_xml"
    return None


def slug(path):
    stem = re.sub(r"[^a-z]", "", path.stem.lower())
    stem = stem.replace("upsimulator", "").replace("graterone", "greaterone").replace("simulationoutput", "")
    stem = stem.removesuffix("problem") if len(stem) > 8 else stem
    if stem in GENERIC_STEMS or not stem:
        stem = re.sub(r"[^a-z]", "", path.parent.name.lower())
    return stem


def is_simulation_output(path):
    name = re.sub(r"[^a-z]", "", path.stem.lower())
    return path.suffix.lower() == ".txt" and "output" in name and "outputresult" not in name


def translate(path, fmt, timeout=90):
    """Return (xml text or None, kpl text or None, log)."""
    with tempfile.TemporaryDirectory(prefix="snp_") as t:
        t = Path(t)
        src = t / f"source{path.suffix.lower()}"
        shutil.copy(path, src)
        if fmt == "xml":
            out = t / "out.kpl"
            run = subprocess.run(["dotnet", str(SNP_DLL), str(src), str(out)], capture_output=True, text=True, cwd=t, timeout=timeout)
            xml_text = path.read_text(encoding="utf-8-sig", errors="replace")
        else:
            xml_path = t / "out.xml"
            out = t / "out.kpl"
            run = subprocess.run(["dotnet", str(SNP_DLL), str(src), str(xml_path), str(out)], capture_output=True, text=True, cwd=t, timeout=timeout)
            xml_text = xml_path.read_text(encoding="utf-8") if xml_path.exists() else None
        kpl = out.read_text(encoding="utf-8").strip() if out.exists() and out.stat().st_size else None
        return xml_text, kpl, (run.stdout + run.stderr).strip()[:4000]


def process(path):
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    fmt = detect_format(path, text)
    rel = path.relative_to(REPO).as_posix() if str(path).startswith(str(REPO)) else path.name
    rec = {"path": rel, "format": fmt, "slug": slug(path), "code": text.strip(), "status": "skipped", "xml": None, "kpl": None, "log": ""}
    if fmt is None or fmt == "legacy_xml":
        rec["status"] = "unsupported" if fmt else "skipped"
        return rec
    try:
        rec["xml"], rec["kpl"], rec["log"] = translate(path, fmt)
    except subprocess.TimeoutExpired:
        rec.update(status="translate_failed", log="timeout")
        return rec
    if not rec["kpl"]:
        rec["status"] = "translate_failed"
        return rec
    dialect = "kplt" if TEMPLATE_RE.search(rec["kpl"]) else "kpl"
    res = validate.simulate({"id": "snp", "dialect": dialect, "code": rec["kpl"], "source": ""}, validate.DEFAULT_KPW, 60, 10, 1)
    rec.update(status="ok" if res["status"] == "ok" else f"kpw_{res['status']}", dialect=dialect, log=res["message"] or rec["log"])
    return rec


def norm(code):
    return hashlib.sha256(re.sub(r"\s+", "", code or "").encode()).hexdigest()[:12]


def describe_xml(xml_text):
    """Variant and size of an snpSystem XML document."""
    try:
        root = ET.fromstring(xml_text.encode("utf-8").lstrip(b"\xef\xbb\xbf"))
    except ET.ParseError:
        return {}
    kind = (root.get("type") or "standard").lower()
    delays = any(int(r.get("delay") or 0) > 0 for r in root.iter("rule") if (r.get("delay") or "0").isdigit())
    variant = kind if kind in ("weighted", "antispike") else ("delayed" if delays else "standard")
    return {"variant": variant, "neurons": len(list(root.iter("neuron"))), "synapses": len(list(root.iter("synapse"))),
            "rules": len(list(root.iter("rule"))), "indexed": any(e.get("loop") for e in root.iter())}


def group(records):
    parent = list(range(len(records)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    keys = {}
    for i, r in enumerate(records):
        for key in ([("slug", r["slug"])] + ([("kpl", norm(r["kpl"]))] if r["status"] == "ok" else [])):
            if key in keys:
                parent[find(i)] = find(keys[key])
            else:
                keys[key] = i
    groups = {}
    for i, r in enumerate(records):
        groups.setdefault(find(i), []).append(r)
    return list(groups.values())


def write_records(systems, files):
    """One record per distinct source text of every translatable representation, plus the XML converted from non-XML ones."""
    by_path = {f["path"]: f for f in files}
    out, seen = [], set()
    for s in systems:
        for r in s["representations"]:
            f = by_path[r["path"]]
            key = (r["format"], norm(r["code"]))
            if r["status"] != "ok" or key in seen:
                continue
            seen.add(key)
            parent = {"id": norm(r["format"] + r["code"]), "system": s["system"], "system_id": s["id"], "format": r["format"],
                      "path": r["path"], "code": r["code"], "origin": "authored", **describe_xml(f["xml"])}
            out.append(parent)
            if r["format"] != "xml" and f["xml"] and ("xml", norm(f["xml"])) not in seen:
                seen.add(("xml", norm(f["xml"])))
                out.append({**parent, "id": norm("xml" + f["xml"]), "format": "xml", "code": f["xml"].strip(),
                            "origin": f"converted from {r['format']}", "names_of": parent["id"]})
    RECORDS.write_text("".join(json.dumps(o, ensure_ascii=False) + "\n" for o in out), encoding="utf-8")
    print(f"{len(out)} distinct representations -> {RECORDS}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--extra", nargs="*", default=[], type=Path)
    args = ap.parse_args()
    if not SNP_DLL.exists():
        raise SystemExit(f"{SNP_DLL} not found; build SpikingNeuralPreprocessing first")

    candidates = [p for root in ROOTS for p in sorted(root.rglob("*"))
                  if p.is_file() and p.suffix.lower() in (".pli", ".snapse", ".txt", ".xml") and not is_simulation_output(p)]
    candidates += args.extra
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        records = [r for r in pool.map(process, candidates) if r["status"] != "skipped"]

    systems = []
    for members in group(records):
        ok = [m for m in members if m["status"] == "ok"]
        kpls = Counter(norm(m["kpl"]) for m in ok)
        best_kpl = next((m["kpl"] for m in ok if norm(m["kpl"]) == kpls.most_common(1)[0][0]), None) if ok else None
        squeeze = lambda text: re.sub(r"\s+", " ", text)
        similarity = min((difflib.SequenceMatcher(None, squeeze(best_kpl), squeeze(m["kpl"])).ratio() for m in ok), default=1.0)
        xmls = [m for m in ok if m["format"] == "xml"]
        plain = [m for m in xmls if not describe_xml(m["xml"]).get("indexed")]
        authored = (next((m for m in plain if "article" in m["path"]), None) or (plain[0] if plain else None)
                    or (xmls[0] if xmls else (ok[0] if ok else None)))
        info = describe_xml(authored["xml"]) if authored and authored["xml"] else {}
        name = Counter(m["slug"] for m in members).most_common(1)[0][0]
        systems.append({
            "id": norm(authored["xml"] if authored else members[0]["code"]), "system": name, **info,
            "consistent": similarity >= 0.9, "min_similarity": round(similarity, 2), "kpl": best_kpl,
            "xml": authored["xml"] if authored else None,
            "representations": [{k: m[k] for k in ("path", "format", "status", "code", "log")} for m in members]})

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("".join(json.dumps(s, ensure_ascii=False) + "\n" for s in systems), encoding="utf-8")
    write_records(systems, records)
    print(f"{len(records)} source files -> {len(systems)} systems -> {OUT}")
    print(f"  file status: {dict(Counter(r['status'] for r in records))}")
    print(f"  formats: {dict(Counter(r['format'] for r in records))}")
    for s in systems:
        fmts = sorted({(m['format'], m['status'] == 'ok') for m in s["representations"]})
        flag = ""
        print(f"  {s['system'][:26]:26} {s.get('variant', '?'):9} {s.get('neurons', '?'):>3} neurons  {' '.join(f + ('' if ok else '!') for f, ok in fmts)}{flag}")


if __name__ == "__main__":
    main()
