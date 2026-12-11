#!/usr/bin/env python3
"""
Tenebris producer: one job.json  ->  finished vertical MP4 (1080x1920) with
voices, subtitles, motion, optional licensed music, thumbnail and a report.

    python cloud/produce.py --job cloud/examples/test-job.json --out cloud-output/produced

Env:  WORKER_URL, STUDIO_API_TOKEN   free AI images from the Cloudflare Worker (/api/image)
      PEXELS_API_KEY (optional)      free stock video for scenes that set "stock_query"
      PIXABAY_API_KEY (optional)     same, from Pixabay (used when Pexels has no key or no result)
      TENEBRIS_TEST=1                offline test: placeholder images and tone instead of speech

Job format: see docs/PIPELINE.md
"""
import argparse, asyncio, json, os, re, subprocess, sys, urllib.parse, urllib.request
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

W, H, FPS = 1080, 1920, 30
TEST = os.environ.get("TENEBRIS_TEST") == "1"
WORKER_URL = os.environ.get("WORKER_URL", "").rstrip("/")
TOKEN = os.environ.get("STUDIO_API_TOKEN", "")
PEXELS = os.environ.get("PEXELS_API_KEY", "")
PIXABAY = os.environ.get("PIXABAY_API_KEY", "")
UA = "tenebris-produce/1.0"

# Target lengths from the brand vision (seconds). Missing the target is a warning, not a failure.
TARGETS = {"drama": (40, 90), "conspiracy": (60, 100), "viral": (20, 60),
           "skincare": (45, 100), "cyber": (60, 100), "luxury": (30, 90)}
VOICES = {
    "male": ["en-US-GuyNeural", "en-GB-RyanNeural", "en-US-ChristopherNeural", "en-AU-WilliamNeural"],
    "female": ["en-US-JennyNeural", "en-GB-SoniaNeural", "en-US-AriaNeural", "en-AU-NatashaNeural"],
}
FONTS = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
         "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"]


def log(*a):
    print(*a, flush=True)


def run(cmd, cwd=None):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"{cmd[0]} failed: {r.stderr[-1500:]}")
    return r


def duration(path):
    r = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)])
    return float(r.stdout.strip())


def font(size):
    for f in FONTS:
        if os.path.exists(f):
            return ImageFont.truetype(f, size)
    return ImageFont.load_default()


# ---------------------------------------------------------------- images
def cover_crop(src, dest):
    im = Image.open(src).convert("RGB")
    scale = max(W / im.width, H / im.height)
    im = im.resize((round(im.width * scale), round(im.height * scale)), Image.LANCZOS)
    x, y = (im.width - W) // 2, (im.height - H) // 2
    im.crop((x, y, x + W, y + H)).save(dest, quality=95)


def placeholder(text, dest, seed):
    im = Image.new("RGB", (W, H))
    px = im.load()
    for y in range(0, H, 4):
        v = int(20 + 60 * y / H)
        for x in range(0, W, 4):
            c = (v, int(v * 0.6), int(40 + (seed * 37 + x / 8) % 60))
            for dy in range(4):
                for dx in range(4):
                    if x + dx < W and y + dy < H:
                        px[x + dx, y + dy] = c
    d = ImageDraw.Draw(im)
    d.text((60, H // 2 - 100), text[:90], font=font(48), fill=(255, 255, 255))
    im.save(dest, quality=92)


def make_image(prompt, dest, idx):
    """Returns 'ai' (or 'test'). Never returns a placeholder outside TEST mode: it raises instead."""
    if TEST:
        placeholder(prompt, dest, idx)
        return "test"
    errors = []
    if WORKER_URL and TOKEN:
        try:
            req = urllib.request.Request(
                WORKER_URL + "/api/image",
                data=json.dumps({"prompt": prompt, "steps": 4}).encode(),
                headers={"content-type": "application/json", "authorization": "Bearer " + TOKEN, "user-agent": UA})
            data = urllib.request.urlopen(req, timeout=120).read()
            raw = str(dest) + ".raw"
            Path(raw).write_bytes(data)
            cover_crop(raw, dest)
            return "ai"
        except Exception as e:  # noqa
            errors.append(f"Worker /api/image: {e}")
    else:
        errors.append("Worker not configured (WORKER_URL / STUDIO_API_TOKEN secrets missing)")
    hint = ""
    if any(x in e for e in errors for x in ("502", "429", "4006")):
        hint = (" HINT: the free daily picture allowance (Cloudflare Workers AI, 10,000 neurons) is probably used up. "
                "It resets at 00:00 UTC = 06:00 Dhaka. Run again after that, or use stock_query (needs a PIXABAY_API_KEY or PEXELS_API_KEY secret).")
    raise RuntimeError(f"scene {idx + 1}: no AI picture could be made, so the video was NOT built. "
                       "Not using a placeholder picture. Details: " + " | ".join(errors) + hint)


CREDITS = []     # Wikimedia photos used, for the caption credit line
STOCK_CREDITS = []   # Pixabay clips used (Pixabay asks that the source is shown)


def blur_fit(src, dest):
    """Wide photo -> whole photo in the middle of a blurred copy of itself (nothing important is cut off).
    Portrait or near-square photos are simply filled to the frame."""
    from PIL import ImageFilter
    im = Image.open(src).convert("RGB")
    if im.height >= im.width * 0.9:
        cover_crop(src, dest)
        return
    sc = max(W / im.width, H / im.height)
    bg = im.resize((round(im.width * sc), round(im.height * sc)), Image.LANCZOS)
    x, y = (bg.width - W) // 2, (bg.height - H) // 2
    bg = bg.crop((x, y, x + W, y + H)).filter(ImageFilter.GaussianBlur(38))
    bg = Image.eval(bg, lambda v: int(v * 0.55))
    fh = round(im.height * W / im.width)
    bg.paste(im.resize((W, fh), Image.LANCZOS), (0, (H - fh) // 2))
    bg.save(dest, quality=95)


def wiki_image(query, dest, notes):
    """One free-licence photo from Wikimedia Commons (public domain / CC0 / CC BY / CC BY-SA, no people).
    Returns the credit dict, or None if nothing suitable was found."""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import fetch_images as fi
        pages = fi.query_pages({"generator": "search", "gsrsearch": query + " filetype:bitmap",
                                "gsrnamespace": "6", "gsrlimit": "30"})
        pages.sort(key=lambda pg: pg.get("index", 0))
        for pg in pages:
            cand, _why = fi.analyse(pg, False)
            if not cand:
                continue
            raw = str(dest) + ".wiki.jpg"
            fi.save(cand["url"], raw)
            blur_fit(raw, dest)
            return cand
        notes.append(f"no free Wikimedia photo found for '{query}'")
    except Exception as e:  # noqa
        notes.append(f"Wikimedia lookup failed for '{query}': {e}")
    return None


def pexels_clip(query, dest):
    """Download one portrait stock clip. Returns True on success."""
    if not PEXELS:
        return False
    try:
        url = "https://api.pexels.com/videos/search?" + urllib.parse.urlencode(
            {"query": query, "orientation": "portrait", "size": "medium", "per_page": 5})
        req = urllib.request.Request(url, headers={"Authorization": PEXELS, "user-agent": UA})
        vids = json.load(urllib.request.urlopen(req, timeout=60)).get("videos", [])
        for v in vids:
            files = [f for f in v.get("video_files", []) if f.get("file_type") == "video/mp4" and (f.get("height") or 0) >= 1280]
            files.sort(key=lambda f: f.get("height") or 0)
            if files:
                req = urllib.request.Request(files[0]["link"], headers={"user-agent": UA})
                Path(dest).write_bytes(urllib.request.urlopen(req, timeout=180).read())
                return True
    except Exception as e:  # noqa
        log(f"  stock clip failed ({e})")
    return False


def pixabay_clip(query, dest):
    """Download one Pixabay stock clip (free key). Returns the credit dict, or None."""
    if not PIXABAY:
        return None
    try:
        url = "https://pixabay.com/api/videos/?" + urllib.parse.urlencode(
            {"key": PIXABAY, "q": query[:100], "video_type": "film", "safesearch": "true", "per_page": 12})
        hits = json.load(urllib.request.urlopen(urllib.request.Request(url, headers={"user-agent": UA}), timeout=60)).get("hits", [])
        for h in hits:
            vids = h.get("videos") or {}
            # large can be empty; take the biggest rendition that has a link, but at least 720 px high
            opts = [vids[k] for k in ("large", "medium", "small") if (vids.get(k) or {}).get("url")]
            opts = [o for o in opts if min(o.get("width") or 0, o.get("height") or 0) >= 720 or o is opts[0]]
            if not opts or (h.get("duration") or 0) < 3:
                continue
            req = urllib.request.Request(opts[0]["url"], headers={"user-agent": UA})
            Path(dest).write_bytes(urllib.request.urlopen(req, timeout=180).read())
            return {"id": h.get("id"), "page": h.get("pageURL"), "user": h.get("user", "")}
    except Exception as e:  # noqa
        log(f"  pixabay clip failed ({e})")
    return None


def stock_clip(query, dest):
    """Pexels first, then Pixabay. Returns True on success; Pixabay clips are logged for the credit line."""
    if pexels_clip(query, dest):
        return True
    cred = pixabay_clip(query, dest)
    if cred:
        STOCK_CREDITS.append(cred)
        return True
    return False


# ---------------------------------------------------------------- voice
async def _tts(text, voice, rate, pitch, dest):
    import edge_tts
    await edge_tts.Communicate(text, voice, rate=rate, pitch=pitch).save(dest)


def make_voice(text, voice, rate, pitch, dest, fallbacks=()):
    """Speech with a fixed voice. If that voice is refused, the next voice of the same gender is tried (and logged)."""
    if TEST:
        secs = max(1.0, len(text.split()) * 0.38)
        run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"sine=frequency=220:duration={secs}", "-c:a", "libmp3lame", str(dest)])
        return voice
    last = None
    for v in [voice, *[f for f in fallbacks if f != voice]]:
        try:
            asyncio.run(_tts(text, v, rate, pitch, str(dest)))
            if Path(dest).exists() and Path(dest).stat().st_size > 500:
                if v != voice:
                    log(f"  voice {voice} was refused, used {v} instead")
                return v
        except Exception as e:  # noqa
            last = e
            log(f"  voice {v} failed: {str(e)[:100]}")
    raise RuntimeError(f"no voice could speak this line: {last}")


VOICE_RE = re.compile(r"^[a-z]{2,3}-[A-Z]{2}-[A-Za-z]+Neural$")      # real edge-tts names only
NARRATOR_BY_GENDER = {"female": "en-US-AriaNeural", "male": "en-US-GuyNeural"}


def speaker_key(name):
    """'Narrator', 'narrator', 'voiceover' -> 'narrator'. Any other speaker keeps its own name."""
    n = str(name or "narrator").strip()
    return "narrator" if n.lower() in ("narrator", "narration", "voiceover", "voice-over", "vo", "") else n


def norm_cast(raw):
    """Accept the shapes people really send and turn them into {name: {voice?, gender?, rate?, pitch?}}:
       {"Mira": {"gender": "female"}} | {"Mira": "en-US-AriaNeural"} | [{"id": "narrator", "voice": "..."}] | ["Narrator"].
       A 'voice' that is not a real edge-tts name (e.g. 'female_warm_editorial') is used only as a gender hint."""
    items = []
    if isinstance(raw, dict):
        items = list(raw.items())
    elif isinstance(raw, list):
        for it in raw:
            if isinstance(it, dict):
                k = it.get("id") or it.get("name") or it.get("speaker")
                if k:
                    items.append((k, it))
            elif isinstance(it, str) and it.strip():
                items.append((it, {}))
    out = {}
    for k, v in items:
        v = {"voice": v} if isinstance(v, str) else (dict(v) if isinstance(v, dict) else {})
        voice = v.get("voice")
        if voice is not None and not (isinstance(voice, str) and VOICE_RE.match(voice)):
            v.pop("voice", None)
            low = str(voice).lower()
            if "female" in low or "woman" in low:
                v.setdefault("gender", "female")
            elif "male" in low or "man" in low:
                v.setdefault("gender", "male")
        out[speaker_key(k)] = v
    return out


class Cast:
    """Gives every speaker their own voice. Explicit voice wins, else a gender pool in order."""
    def __init__(self, job):
        self.cfg = norm_cast(job.get("cast"))
        nv = job.get("narrator_voice")
        self.narrator = nv if isinstance(nv, str) and VOICE_RE.match(nv) else "en-US-GuyNeural"
        ng = (self.cfg.get("narrator") or {}).get("gender")
        if not (isinstance(nv, str) and VOICE_RE.match(nv)) and ng in NARRATOR_BY_GENDER:
            self.narrator = NARRATOR_BY_GENDER[ng]
        self.assigned, self.used = {}, {self.narrator}

    def key(self, scene):
        return speaker_key(scene.get("speaker"))

    def voice_for(self, scene):
        name = self.key(scene)
        v0 = scene.get("voice")
        if isinstance(v0, str) and VOICE_RE.match(v0):
            return v0, scene.get("rate", "+0%"), scene.get("pitch", "+0Hz")
        c = self.cfg.get(name, {})
        if name not in self.assigned:
            if c.get("voice"):
                v = c["voice"]
            elif name == "narrator":
                v = self.narrator
            else:
                pool = VOICES.get(c.get("gender", "male"), VOICES["male"])
                v = next((p for p in pool if p not in self.used), pool[0])
            self.assigned[name] = v
            self.used.add(v)
        return self.assigned[name], c.get("rate", "+0%"), c.get("pitch", "+0Hz")


# ---------------------------------------------------------------- subtitles
def ass_time(t):
    h, m, s = int(t // 3600), int(t % 3600 // 60), t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def chunks(text, max_words=4, max_chars=26):
    out, cur = [], []
    for w in text.split():
        if cur and (len(cur) >= max_words or len(" ".join(cur + [w])) > max_chars):
            out.append(" ".join(cur)); cur = []
        cur.append(w)
        if w.endswith((".", "?", "!", "…")):
            out.append(" ".join(cur)); cur = []
    if cur:
        out.append(" ".join(cur))
    return out


def clean(s):
    return s.replace("{", "(").replace("}", ")").replace("\n", " ")


def srt_time(t):
    return f"{int(t // 3600):02d}:{int(t % 3600 // 60):02d}:{int(t % 60):02d},{int(t % 1 * 1000):03d}"


def write_subs(events, hook, ass_path, srt_path, fontname, badge=None, badge_until=None, end_card=None, card_start=None, card_end=None):
    """Black-box subtitles (like viral drama reels), a hook at the top, a series badge, and an optional end card."""
    box = "&H40000000"     # 25% transparent black. BorderStyle 3 = opaque box; Outline = box padding
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Sub,{fontname},58,&H00FFFFFF,&H000000FF,{box},{box},-1,0,0,0,100,100,0,0,3,12,0,2,90,90,340,1
Style: Hook,{fontname},70,&H0000D7FF,&H000000FF,{box},{box},-1,0,0,0,100,100,0,0,3,14,0,8,90,90,340,1
Style: Badge,{fontname},32,&H00E8F0F5,&H000000FF,{box},{box},-1,0,0,0,100,100,2,0,3,8,0,8,60,60,215,1
Style: Card1,{fontname},84,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,2,0,1,4,3,5,60,60,0,1
Style: Card2,{fontname},46,&H0000D7FF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,1,0,1,3,2,5,60,60,0,1
Style: Dim,{fontname},20,&H00000000,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1

[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""
    import textwrap
    lines = []
    if badge:
        lines.append(f"Dialogue: 2,{ass_time(0.0)},{ass_time(badge_until or 60)},Badge,,0,0,0,,{clean(badge).upper()}")
    if hook:
        wrapped = "\\N".join(textwrap.wrap(clean(hook).upper(), 15)[:3])   # ASS needs explicit line breaks
        lines.append(f"Dialogue: 1,{ass_time(0.2)},{ass_time(3.0)},Hook,,0,0,0,,{{\\fad(120,200)}}{wrapped}")
    srt = []
    for i, (a, b, txt) in enumerate(events, 1):
        lines.append(f"Dialogue: 0,{ass_time(a)},{ass_time(b)},Sub,,0,0,0,,{clean(txt)}")
        srt.append(f"{i}\n{srt_time(a)} --> {srt_time(b)}\n{txt}\n")
    if end_card and card_start is not None:
        e = ass_time(card_end)
        lines.append(f"Dialogue: 3,{ass_time(card_start)},{e},Dim,,0,0,0,,{{\\an7\\pos(0,0)\\p1\\1c&H000000&\\1a&H55&\\fad(350,0)}}m 0 0 l {W} 0 {W} {H} 0 {H}{{\\p0}}")
        lines.append(f"Dialogue: 4,{ass_time(card_start + 0.25)},{e},Card1,,0,0,0,,{{\\an5\\pos({W // 2},{H // 2 - 40})\\fad(300,0)}}{clean(end_card[0])}")
        if len(end_card) > 1:
            lines.append(f"Dialogue: 4,{ass_time(card_start + 0.55)},{e},Card2,,0,0,0,,{{\\an5\\pos({W // 2},{H // 2 + 70})\\fad(300,0)}}{clean(end_card[1])}")
    Path(ass_path).write_text(head + "\n".join(lines) + "\n", encoding="utf-8")
    Path(srt_path).write_text("\n".join(srt), encoding="utf-8")


# ---------------------------------------------------------------- scene video
def motion_expr(kind, n):
    return {
        "zoom_in": f"z='1+0.28*on/{n}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'",
        "zoom_out": f"z='1.28-0.28*on/{n}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'",
        "pan_left": f"z='1.22':x='(iw-iw/zoom)*(1-on/{n})':y='ih/2-(ih/zoom/2)'",
        "pan_right": f"z='1.22':x='(iw-iw/zoom)*(on/{n})':y='ih/2-(ih/zoom/2)'",
    }[kind]


MOTIONS = ["zoom_in", "pan_left", "zoom_out", "pan_right"]


CLIPS_DIR = Path("clips").resolve()


NATIVE = {}      # scene -> native size of the AI clip, for the honesty report


def probe_size(path):
    r = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0", str(path)])
    w, h = r.stdout.strip().split(",")[:2]
    return int(w), int(h)


def grade_chain(grain):
    """Upscale with Lanczos, a little sharpening, a gentle film look. This is an UPSCALE, not native resolution."""
    f = (f"scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{H},"
         "unsharp=5:5:0.55:3:3:0.0,eq=contrast=1.05:saturation=0.94:gamma=0.98,vignette=angle=PI/6")
    if grain:
        f += ",noise=alls=6:allf=t"
    return f


def ai_clip_video(idx, scene, dur, fade, vid, work, notes, job=None):
    """Use a real AI-generated clip. Smooths it (24->30 fps interpolation), slows it by up to 1.25x to fit the speech,
    and only then loops it (boomerang). Everything that is not a plain clip is said in notes."""
    job = job or {}
    clip = CLIPS_DIR / scene["ai_clip"]
    if not clip.exists():
        raise RuntimeError(f"scene {idx+1}: AI clip '{scene['ai_clip']}' is missing. "
                           "Not substituting a still picture.")
    cd = duration(clip)
    NATIVE[idx + 1] = probe_size(clip)
    src = clip
    interp = job.get("interpolate", True)
    factor = min(dur / cd, 1.25) if cd < dur else 1.0
    mi = f"minterpolate=fps={FPS}:mi_mode=mci:mc_mode=aobmc:vsbmc=1"
    if factor > 1.03 or interp:
        sm = work / f"s{idx}_smooth.mp4"
        vf = (f"setpts={factor:.4f}*PTS," if factor > 1.03 else "") + (mi if interp else f"fps={FPS}")
        run(["ffmpeg", "-y", "-i", str(clip), "-vf", vf, "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "14", str(sm)])
        src = sm
        if factor > 1.03:
            notes.append(f"scene {idx+1}: AI clip {cd:.1f}s slowed x{factor:.2f} (frame-interpolated) to cover {dur:.1f}s of speech")
            cd = cd * factor
    if cd + 0.15 < dur:
        boom = work / f"s{idx}_boom.mp4"
        run(["ffmpeg", "-y", "-i", str(src), "-filter_complex",
             "[0:v]split[a][b];[b]reverse[r];[a][r]concat=n=2:v=1:a=0[v]", "-map", "[v]", "-an", str(boom)])
        src = boom
        notes.append(f"scene {idx+1}: AI clip {cd:.1f}s was looped (forward/backward) to cover {dur:.1f}s of speech")
    run(["ffmpeg", "-y", "-stream_loop", "-1", "-i", str(src), "-t", f"{dur:.2f}", "-an",
         "-vf", f"{grade_chain(job.get('grain', False))},{fade},fps={FPS},format=yuv420p",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", str(vid)])
    thumb = work / f"s{idx}.jpg"
    run(["ffmpeg", "-y", "-i", str(clip), "-frames:v", "1",
         "-vf", f"scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{H}", str(thumb)])
    return thumb


def build_scene(idx, scene, voice_path, dur, work, notes=None, job=None):
    notes = notes if notes is not None else []
    n = round(dur * FPS)
    vid = work / f"s{idx}_v.mp4"
    stock = work / f"s{idx}_stock.mp4"
    fade = f"fade=t=in:st=0:d=0.1,fade=t=out:st={dur - 0.1:.2f}:d=0.1"
    source = "image"
    if scene.get("ai_clip") or scene.get("ai_video"):
        if not scene.get("ai_clip"):
            raise RuntimeError(f"scene {idx+1} wants an AI video clip but none was produced. "
                               "Not substituting a still picture.")
        thumb = ai_clip_video(idx, scene, dur, fade, vid, work, notes, job)
        out = work / f"s{idx}.mp4"
        run(["ffmpeg", "-y", "-i", str(vid), "-i", str(voice_path),
             "-filter_complex", f"[1:a]aresample=48000,apad,atrim=0:{dur:.3f}[a]",
             "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-ar", "48000", "-ac", "2",
             "-b:a", "160k", "-t", f"{dur:.3f}", str(out)])
        return out, "ai_video", thumb
    if scene.get("stock_query") and not TEST and stock_clip(scene["stock_query"], stock):
        source = "stock"
        run(["ffmpeg", "-y", "-stream_loop", "-1", "-i", str(stock), "-t", f"{dur:.2f}", "-an",
             "-vf", f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS},{fade},format=yuv420p",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", str(vid)])
    img = work / f"s{idx}.jpg"
    if source == "image" and scene.get("image_file"):   # picture made earlier with the studio and checked by eye
        cover_crop(Path(scene["image_file"]), img)
        src = "ai"
    else:
        wq = scene.get("wiki_query") if source == "image" else None
        cred = wiki_image(wq, img, notes) if (wq and not TEST) else None
        if cred:
            CREDITS.append(cred)
            src = "wiki"
        elif wq and not TEST and not scene.get("image_prompt"):
            raise RuntimeError(f"scene {idx+1}: no free Wikimedia photo found for '{wq}' and the scene has no "
                               "image_prompt to fall back on. Change wiki_query or add an image_prompt.")
        else:
            src = make_image(scene.get("image_prompt", "cinematic scene"), img, idx) if source == "image" else "stock"
    if source == "image":
        kind = scene.get("motion") or MOTIONS[idx % 4]
        vf = f"scale={W*2}:{H*2},zoompan={motion_expr(kind, n)}:d={n}:s={W}x{H}:fps={FPS},{fade},format=yuv420p"
        run(["ffmpeg", "-y", "-i", str(img), "-vf", vf, "-frames:v", str(n),
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", str(vid)])
    out = work / f"s{idx}.mp4"
    run(["ffmpeg", "-y", "-i", str(vid), "-i", str(voice_path),
         "-filter_complex", f"[1:a]aresample=48000,apad,atrim=0:{dur:.3f}[a]",
         "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "160k",
         "-t", f"{dur:.3f}", str(out)])
    return out, src, (img if source == "image" else None)


# ---------------------------------------------------------------- synthesized sound (original, licence-free)
def make_bed(kind, dur, dest):
    """'tense': low detuned drones, a slow heartbeat-like pulse and soft rain. Made from maths, so no licence issue."""
    d = f"{dur:.2f}"
    pulse = "0.8*sin(2*PI*46*t)*pow(max(0,sin(2*PI*1.1*t)),8)"
    cmd = ["ffmpeg", "-y",
           "-f", "lavfi", "-t", d, "-i", "sine=frequency=55:sample_rate=48000",
           "-f", "lavfi", "-t", d, "-i", "sine=frequency=82.9:sample_rate=48000",
           "-f", "lavfi", "-t", d, "-i", "sine=frequency=110.7:sample_rate=48000",
           "-f", "lavfi", "-t", d, "-i", "anoisesrc=color=pink:sample_rate=48000:amplitude=0.5",
           "-f", "lavfi", "-t", d, "-i", f"aevalsrc=exprs='{pulse}':s=48000",
           "-filter_complex",
           "[0]volume=0.50[a];[1]volume=0.28,tremolo=f=0.13:d=0.7[b];[2]volume=0.16,tremolo=f=0.21:d=0.6[c];"
           "[3]highpass=f=1800,lowpass=f=7500,volume=0.10[rain];[4]volume=0.55[pl];"
           f"[a][b][c][rain][pl]amix=inputs=5:normalize=0,lowpass=f=9000,afade=t=in:d=2,afade=t=out:st={max(dur - 1.5, 0):.2f}:d=1.5,"
           "aformat=sample_rates=48000:channel_layouts=stereo[o]",
           "-map", "[o]", str(dest)]
    run(cmd)


def make_impact(dest):
    """One low boom with a noise tail, for the cliffhanger."""
    run(["ffmpeg", "-y",
         "-f", "lavfi", "-t", "1.8", "-i", "aevalsrc=exprs='0.9*exp(-2.4*t)*sin(2*PI*(44-9*t)*t)':s=48000",
         "-f", "lavfi", "-t", "1.8", "-i", "anoisesrc=color=brown:sample_rate=48000:amplitude=0.6",
         "-filter_complex", "[1]lowpass=f=900,afade=t=out:st=0.05:d=1.2,volume=0.35[n];[0][n]amix=inputs=2:normalize=0,"
         "aformat=sample_rates=48000:channel_layouts=stereo[o]", "-map", "[o]", str(dest)])


# ---------------------------------------------------------------- thumbnail
def make_thumb(img_path, title, dest):
    if img_path and Path(img_path).exists():
        im = Image.open(img_path).convert("RGB")
    else:
        im = Image.new("RGB", (W, H), (20, 20, 30))
    d = ImageDraw.Draw(im)
    f = font(96)
    words, lines, cur = title.upper().split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if d.textlength(t, font=f) > W - 140 and cur:
            lines.append(cur); cur = w
        else:
            cur = t
    lines.append(cur)
    y = H - 520 - len(lines) * 60
    for ln in lines:
        x = (W - d.textlength(ln, font=f)) / 2
        for ox in (-4, 0, 4):
            for oy in (-4, 0, 4):
                d.text((x + ox, y + oy), ln, font=f, fill=(0, 0, 0))
        d.text((x, y), ln, font=f, fill=(255, 255, 255))
        y += 120
    im.save(dest, quality=93)


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--job", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    job = json.loads(Path(a.job).read_text(encoding="utf-8"))
    out = Path(a.out).resolve(); out.mkdir(parents=True, exist_ok=True)
    work = out / "work"; work.mkdir(exist_ok=True)

    scenes = job.get("scenes") or []
    if not scenes:
        sys.exit("job has no scenes")
    dept = job.get("dept", "")
    cast = Cast(job)
    warnings, sources = [], []
    events, scene_files, t0, thumb_img = [], [], 0.0, None

    for i, sc in enumerate(scenes):
        text = (sc.get("text") or "").strip()
        if not text:
            sys.exit(f"scene {i+1} has no text (silent scenes are not allowed)")
        voice, rate, pitch = cast.voice_for(sc)
        log(f"scene {i+1}/{len(scenes)}  voice={voice}")
        vp = work / f"s{i}_voice.mp3"
        gender = (cast.cfg.get(cast.key(sc), {}) or {}).get("gender", "male")
        used = make_voice(text, voice, rate, pitch, vp, fallbacks=VOICES.get(gender, VOICES["male"]))
        if used != voice:
            warnings.append(f"voice {voice} unavailable, {used} used for scene {i+1}")
        vdur = duration(vp)
        dur = max(float(sc.get("min_seconds", 2.5)), vdur + 0.4)
        f, src, img = build_scene(i, sc, vp, dur, work, warnings, job)
        scene_files.append(f); sources.append(src)
        if i == 0 and img:
            thumb_img = img
        lead = 0.1
        parts = chunks(text, int(job.get('sub_words', 4)), 22 if job.get('badge') else 26)
        total = sum(len(p) for p in parts) or 1
        span = max(vdur - 0.05, 0.5)
        cur = t0 + lead
        for p in parts:
            seg = span * len(p) / total
            events.append((cur, cur + seg, p)); cur += seg
        t0 += dur

    concat = work / "concat.txt"
    concat.write_text("".join(f"file '{p.name}'\n" for p in scene_files))
    base = work / "base.mp4"
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "concat.txt", "-c", "copy", "base.mp4"], cwd=work)
    total_dur = duration(base)

    card = job.get("end_card")
    card_dur = 2.4 if card else 0.0
    full_dur = total_dur + card_dur
    write_subs(events, job.get("hook"), out / "subs.ass", out / "subs.srt", job.get("font", "DejaVu Sans"),
               badge=job.get("badge"), badge_until=total_dur, end_card=card, card_start=total_dur, card_end=full_dur)

    music = job.get("music")
    final = out / "final.mp4"
    base_cmd = ["ffmpeg", "-y", "-i", str(base)]
    music_used = None
    bed = None
    if isinstance(music, str) and music.startswith("synth:"):
        bed = work / "bed.wav"
        make_bed(music.split(":", 1)[1], full_dur + 1.0, bed)
        music_used = music + " (synthesized by the renderer)"
    elif music and Path(music).exists():
        bed = Path(music)
        music_used = str(bed)
    elif music:
        warnings.append(f"music file not found: {music} (rendered without music)")
    else:
        warnings.append("no music set (voice only)")
    vchain = f"[0:v]{'tpad=stop_mode=clone:stop_duration=%.2f,' % card_dur if card else ''}ass=subs.ass[v]"
    if bed:
        base_cmd += ["-stream_loop", "-1", "-i", str(bed)]
        impact_ms = max(int((total_dur - 0.35) * 1000), 0)
        if card:
            imp = work / "impact.wav"
            make_impact(imp)
            base_cmd += ["-i", str(imp)]
            mix = (f"[2:a]adelay={impact_ms}|{impact_ms},volume=0.8[im];"
                   f"[vo][duck][im]amix=inputs=3:duration=first:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=11[a]")
        else:
            mix = "[vo][duck]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=11[a]"
        fc = (f"{vchain};[0:a]apad=whole_dur={full_dur:.3f}[a0];[a0]asplit=2[vo][key];[1:a]volume=0.45[m];"
              f"[m][key]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=500[duck];{mix}")
    else:
        fc = f"{vchain};[0:a]apad=whole_dur={full_dur:.3f},loudnorm=I=-14:TP=-1.5:LRA=11[a]"
    run(
        base_cmd + ["-filter_complex", fc, "-map", "[v]", "-map", "[a]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-maxrate", "9M", "-bufsize", "18M", "-pix_fmt", "yuv420p", "-r", str(FPS),
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", "-t", f"{full_dur:.3f}", str(final)],
        cwd=out)

    make_thumb(thumb_img, job.get("thumb_text") or job.get("title", "TENEBRIS"), out / "thumb.jpg")

    # ---- verify the result, do not trust it
    probe = json.loads(run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(final)]).stdout)
    v = next((s for s in probe["streams"] if s["codec_type"] == "video"), None)
    au = next((s for s in probe["streams"] if s["codec_type"] == "audio"), None)
    fdur = float(probe["format"]["duration"])
    vol = run(["ffmpeg", "-i", str(final), "-af", "volumedetect", "-vn", "-f", "null", "-"]).stderr
    m = re.search(r"mean_volume:\s*(-?[\d.]+) dB", vol)
    mean_db = float(m.group(1)) if m else None
    failures = []
    if not v or (v["width"], v["height"]) != (W, H):
        failures.append("video is not 1080x1920")
    if not au:
        failures.append("no audio stream")
    if mean_db is None or mean_db < -50:
        failures.append(f"audio is silent (mean {mean_db} dB)")
    lo, hi = TARGETS.get(dept, (15, 180))
    if fdur < lo:
        warnings.append(f"shorter than the {dept or 'default'} target ({fdur:.0f}s < {lo}s)")
    if fdur > hi:
        warnings.append(f"longer than the {dept or 'default'} target ({fdur:.0f}s > {hi}s)")
    if "placeholder" in sources:
        warnings.append("some scenes used placeholder pictures (AI image call failed)")
    if TEST:
        warnings.append("TEST MODE: placeholder pictures and tone instead of speech")

    # Honest labelling of what each scene really is.
    names = {"stock": "stock_footage", "ai_video": "ai_video"}
    kinds = [names.get(x, "motion_still") for x in sources]
    video_kind = kinds[0] if len(set(kinds)) == 1 else "mixed: " + ", ".join(
        f"{kinds.count(k)}x {k}" for k in sorted(set(kinds)))
    if job.get("video_mode") == "ai" and any(k != "ai_video" for k in kinds):
        failures.append("job asked for video_mode=ai but not every scene is a real AI video clip; "
                        "refusing to label it AI video.")
    if "ai_video" not in kinds:
        warnings.append("NOT AI-GENERATED VIDEO: scenes are animated still images / stock footage (video_kind=" + video_kind + ")")
    elif any(k != "ai_video" for k in kinds):
        warnings.append("PARTLY AI VIDEO: " + video_kind)

    meta = {
        "video_kind": video_kind, "scene_video_kinds": kinds,
        "id": job.get("id"), "dept": dept, "title": job.get("title"),
        "caption": job.get("caption"), "description": job.get("description"),
        "hashtags": job.get("hashtags", []), "music": music_used, "music_credit": job.get("music_credit"),
        "scene_sources": sources, "voices": cast.assigned,
        "photo_credits": [{"title": c["title"], "author": c["author"], "licence": c["licence"], "page": c["page"]}
                          for c in CREDITS],
        "credit_line": " | ".join(filter(None, [
            ("Photos: " + "; ".join(
                f"{c['title'].replace('File:', '')[:70]} by {c['author'][:40]} ({c['licence']}), Wikimedia Commons"
                for c in CREDITS)) if CREDITS else "",
            ("Stock video: " + ", ".join(sorted({(c['user'] or 'Pixabay') for c in STOCK_CREDITS})) + " on Pixabay")
            if STOCK_CREDITS else ""])) or None,
        "duration_seconds": round(fdur, 1), "mean_volume_db": mean_db,
        "size": [v["width"], v["height"]] if v else None,
        "warnings": warnings, "failures": failures,
        "label_notes": job.get("label_notes"),
        "native_clip_sizes": {str(k): list(v) for k, v in NATIVE.items()},
        "upscaled": bool(NATIVE),
        "resolution_note": (f"AI clips are made at {sorted(set(NATIVE.values()))[0][0]}x{sorted(set(NATIVE.values()))[0][1]} "
                            f"and upscaled to {W}x{H} (Lanczos, mild sharpening, grain). Frame rate smoothed to {FPS} fps by interpolation. "
                            "This is NOT native 4K.") if NATIVE else None,
    }
    (out / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    log(json.dumps(meta, indent=2, ensure_ascii=False))
    for p in work.glob("*"):
        p.unlink()
    work.rmdir()
    if failures:
        sys.exit("QUALITY GATE FAILED: " + "; ".join(failures))


if __name__ == "__main__":
    main()
