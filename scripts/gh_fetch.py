#!/usr/bin/env python3
"""Fetch anime wallpapers from per-series GitHub repos.

GitHub is the one image host the sandbox can reach. Big generic wallpaper repos
are flat and unlabelled, but searching "<series> wallpaper" turns up small repos
named after the series itself - so the series name comes from the search term
and no image recognition is needed.

Skips repos that are apps rather than image dumps (low image-to-file ratio).
"""
import os, io, json, time, hashlib, subprocess, urllib.request, urllib.error
from PIL import Image, ImageOps

SERIES = [s.strip() for s in os.environ.get("SERIES", "").split(",") if s.strip()]
PER = int(os.environ.get("PER_SERIES", "6"))
UA = {"User-Agent": "AniPixBot/1.0"}
IMG_EXT = (".jpg", ".jpeg", ".png", ".webp")
OUT = "staging"
os.makedirs(OUT, exist_ok=True)


def gh(*a):
    r = subprocess.run(["gh", "api"] + list(a), capture_output=True, text=True)
    return r.stdout


def search_repos(term):
    q = urllib.request.quote(f"{term} wallpaper")
    out = gh(f"search/repositories?q={q}&sort=stars&per_page=8")
    try:
        return json.loads(out).get("items", [])
    except Exception:
        return []


def image_files(repo, branch):
    out = gh(f"repos/{repo}/git/trees/{branch}?recursive=1")
    try:
        tree = json.loads(out).get("tree", [])
    except Exception:
        return []
    blobs = [t["path"] for t in tree if t.get("type") == "blob"]
    if not blobs:
        return []
    imgs = [p for p in blobs if p.lower().endswith(IMG_EXT)]
    if len(imgs) < 4:
        return []
    # skip app repos: images must be most of the tree
    if len(imgs) / len(blobs) < 0.5:
        return []
    return imgs


def is_padded(im):
    """True when the artwork sits in a band with blurred padding above and below.

    ImageOps.fit crops to fill, so a wide source gets its sides cut. The other
    failure mode is the opposite: a source that is already 1080x1920 but was
    exported with the scene letterboxed and the empty areas filled with a blur.
    Both look broken on a phone.

    The test compares detail in the top and bottom bands against the middle.
    Requiring the middle to carry real detail (over 8) is what keeps flat or
    minimal wallpapers out of the result - they have low detail everywhere, so
    they never look like padding.
    """
    try:
        import numpy as np
        from PIL import ImageFilter
        g = im.convert("L")
        a = np.asarray(g, dtype=np.float32)
        h = a.shape[0]
        def detail(band):
            b = Image.fromarray(band.astype(np.uint8)).filter(ImageFilter.GaussianBlur(2))
            return float(np.abs(band - np.asarray(b, dtype=np.float32)).mean())
        top = detail(a[:max(2, int(h * 0.12))])
        bot = detail(a[int(h * 0.88):])
        mid = detail(a[int(h * 0.38):int(h * 0.62)])
        if mid < 8:
            return False
        return ((top + bot) / 2) < 0.25 * mid
    except Exception:
        return False


def process(url, term, seen):
    wid = "wg" + hashlib.md5(url.encode()).hexdigest()[:9]
    if wid in seen:
        return None
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as r:
        data = r.read()
    if len(data) < 40000:
        return None
    im = Image.open(io.BytesIO(data)).convert("RGB")
    if im.width < 700 or im.height < 1000:
        return None
    # Reject anything that is not already portrait. ImageOps.fit crops to fill,
    # so a landscape or square source loses a third of its width and the artwork
    # ends up sliced - that is what users were seeing.
    if im.width / im.height > 0.72:
        return None
    if is_padded(im):
        return None
    full = ImageOps.fit(im, (1080, 1920), method=Image.LANCZOS, centering=(0.5, 0.36))
    if is_padded(full):
        return None
    full.save(f"{OUT}/{wid}.webp", "WEBP", quality=85, method=6)
    full.resize((360, 640), Image.LANCZOS).save(f"{OUT}/{wid}_thumb.webp", "WEBP", quality=80, method=6)
    seen.add(wid)
    return {"id": wid, "series": term,
            "tags": [term.lower(), "anime", "portrait", "wallpaper"]}


manifest = []
seen = set()
for term in SERIES:
    got = 0
    repos = search_repos(term)
    print(f"\n{term!r}: {len(repos)} repos found")
    for rp in repos:
        if got >= PER:
            break
        name, branch = rp["full_name"], rp.get("default_branch", "main")
        imgs = image_files(name, branch)
        if not imgs:
            print(f"   skip {name} (not an image repo)")
            continue
        print(f"   using {name} ({len(imgs)} images)")
        for p in imgs:
            if got >= PER:
                break
            url = f"https://raw.githubusercontent.com/{name}/{branch}/{urllib.request.quote(p)}"
            try:
                e = process(url, term, seen)
                if e:
                    e["repo"] = name
                    manifest.append(e)
                    got += 1
            except Exception as ex:
                pass
            time.sleep(0.05)
    print(f"   -> kept {got}")

json.dump(manifest, open(f"{OUT}/manifest.json", "w"), indent=1)
print(f"\nTOTAL: {len(manifest)}")
