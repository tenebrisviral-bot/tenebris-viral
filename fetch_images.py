#!/usr/bin/env python3
"""Fetch FREE-LICENCE images from Wikimedia Commons for objects, places, documents and symbols.

Why this exists: Google Images results are copyrighted and cannot be reused.
Wikimedia Commons only holds public-domain and openly licensed files, and every file
has a licence and an author we can credit.

Spec JSON:
{
  "out_dir": "reel-assets/voynich",
  "items": [
    {"name": "folio-plant", "query": "Voynich manuscript folio plant", "count": 1},
    {"name": "cover", "title": "File:Voynich Manuscript (97).jpg"}
  ]
}
Writes <out_dir>/<name>.jpg (+ <name>-2.jpg ...) and <out_dir>/credits.json.

Rules built in:
- Only PD / CC0 / CC BY / CC BY-SA files. Everything else is skipped.
- Pictures of people are skipped (title / category words). This tool is for
  objects, places, documents and symbols, never for photos of real people.
- Minimum size 900 px on the long side so the picture is sharp in a video.
"""
import io
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

from PIL import Image

API = "https://commons.wikimedia.org/w/api.php"
UA = "StudioTemplate/1.0 (free-licence image fetch; contact: set-your-own-github-url)"
OK_LICENCE = re.compile(r"^(public domain|pd\b|cc0|cc[ -]by(?!-nc)(?!-nd)|cc[ -]by-sa|attribution)", re.I)
BAD_LICENCE = re.compile(r"(nc|nd|fair use|non-commercial|no derivatives)", re.I)
PEOPLE = re.compile(
    r"(portrait|people|person|persons|man\b|woman|women|men\b|births|deaths|politician|singer|actor|actress|"
    r"musician|rapper|celebrity|selfie|crowd|children|boy\b|girl\b|president|king\b|queen\b|emperor|"
    r"photograph of|bust of|statue of)", re.I)


def get(url, binary=False):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read()
            return data if binary else json.loads(data)
        except Exception as e:  # noqa: BLE001
            if attempt == 3:
                raise
            time.sleep(2 + attempt * 3)


def strip_html(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", s or "")).strip()


def query_pages(params):
    p = {"action": "query", "format": "json", "prop": "imageinfo|categories", "cllimit": "max",
         "iiprop": "url|size|mime|extmetadata", "iiurlwidth": "1600", "iiextmetadatafilter":
         "LicenseShortName|Artist|Credit|ObjectName|ImageDescription|UsageTerms|AttributionRequired"}
    p.update(params)
    data = get(API + "?" + urllib.parse.urlencode(p))
    return list((data.get("query", {}).get("pages") or {}).values())


def analyse(page, allow_people=False):
    """Return a candidate dict, or None with a reason string."""
    ii = (page.get("imageinfo") or [None])[0]
    if not ii:
        return None, "no imageinfo"
    title = page.get("title", "")
    if ii.get("mime") not in ("image/jpeg", "image/png"):
        return None, "not jpg/png"
    w, h = ii.get("width", 0), ii.get("height", 0)
    if max(w, h) < 900:
        return None, "too small"
    md = ii.get("extmetadata") or {}
    lic = strip_html((md.get("LicenseShortName") or {}).get("value", ""))
    if not lic or BAD_LICENCE.search(lic) or not OK_LICENCE.search(lic):
        return None, "licence not allowed: " + (lic or "unknown")
    cats = " ".join(c.get("title", "") for c in page.get("categories", []))
    if not allow_people and (PEOPLE.search(title) or PEOPLE.search(cats)):
        return None, "looks like a picture of people"
    return {
        "title": title,
        "url": ii.get("thumburl") or ii.get("url"),
        "page": ii.get("descriptionurl"),
        "licence": lic,
        "author": strip_html((md.get("Artist") or {}).get("value", "")) or "unknown",
        "width": w, "height": h,
    }, ""


def save(url, dest):
    raw = get(url, binary=True)
    im = Image.open(io.BytesIO(raw)).convert("RGB")
    if max(im.size) > 1800:
        im.thumbnail((1800, 1800), Image.LANCZOS)
    im.save(dest, "JPEG", quality=90)
    return im.size


def main():
    spec = json.load(open(sys.argv[1]))
    out = Path(spec["out_dir"])
    out.mkdir(parents=True, exist_ok=True)
    credits, skipped = [], []
    for it in spec["items"]:
        name, want = it["name"], int(it.get("count", 1))
        if it.get("title"):
            pages = query_pages({"titles": it["title"]})
        else:
            pages = query_pages({"generator": "search", "gsrsearch": it["query"] + " filetype:bitmap",
                                 "gsrnamespace": "6", "gsrlimit": "30"})
            pages.sort(key=lambda p: p.get("index", 0))
        got = 0
        for pg in pages:
            ap = bool(it.get("allow_people"))
            if ap and it.get("match") and it["match"].lower() not in pg.get("title", "").lower():
                skipped.append({"item": name, "title": pg.get("title"), "why": "title does not name the person"})
                continue
            cand, why = analyse(pg, ap)
            if not cand:
                skipped.append({"item": name, "title": pg.get("title"), "why": why})
                continue
            fn = f"{name}.jpg" if got == 0 else f"{name}-{got + 1}.jpg"
            try:
                size = save(cand["url"], out / fn)
            except Exception as e:  # noqa: BLE001
                skipped.append({"item": name, "title": cand["title"], "why": f"download failed: {e}"})
                continue
            cand.update({"file": str(out / fn), "size": list(size)})
            credits.append(cand)
            print(f"OK  {fn}  {cand['title']}  [{cand['licence']}]  by {cand['author'][:50]}")
            got += 1
            if got >= want:
                break
        if got < want:
            print(f"WARN {name}: wanted {want}, got {got}")
    json.dump({"credits": credits, "skipped": skipped}, open(out / "credits.json", "w"), indent=1)
    print(f"{len(credits)} images saved, {len(skipped)} skipped -> {out}/credits.json")


if __name__ == "__main__":
    main()
