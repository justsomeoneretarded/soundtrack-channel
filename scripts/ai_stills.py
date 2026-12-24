"""Find actual still images and build the AI slideshow and matching thumbnails."""
import html
import io
import json
from pathlib import Path
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import numpy as np
from PIL import Image, ImageOps

from soundtrack.common import HEIGHT, WIDTH, YEAR, terms
from soundtrack.thumbnails import make_thumbnails, short_character, tmdb_frames
from soundtrack.tmdb import lookup
from soundtrack.visuals import text_timeline
from scripts.ai_motion import motion_slideshow

COMMONS = "https://commons.wikimedia.org/w/api.php"
USER_AGENT = "SoundtrackChannel/1.0 (https://github.com/justsomeoneretarded/soundtrack-channel)"
PHOTO_SECONDS = 14
ETHIOPIAN_SECONDS = 18  # Each photo's time on screen, dissolves included.
# Extra Ethiopian photography searched on Wikimedia Commons at render time, on top of the
# seven reviewed photos in scripts/assets/ethiopian. Only freely licensed, landscape, sharp
# photos are used, and every one is credited.
ETHIOPIAN_QUERIES = (
    "Ethiopian coffee ceremony", "Addis Ababa street", "Lalibela church", "Simien Mountains",
    "Gondar castle", "Lake Tana", "Harar old town", "Ethiopian highlands landscape",
    "Blue Nile Falls", "Axum obelisk", "Bale Mountains", "Omo valley landscape",
)
# Broader searches when the title and mood find too few photos, matched to the purpose.
SCENES = {
    "Study": ("library reading room", "rain on window", "desk lamp night", "city lights night"),
    "Work / Focus": ("city skyline night", "mountain lake morning", "rain on window", "forest fog"),
    "Reading": ("library reading room", "autumn forest path", "rain on window", "lake at dusk"),
    "Sleeping": ("night sky stars", "full moon clouds", "calm lake dusk", "snowy forest night"),
    "Meditation": ("calm lake dusk", "misty mountains", "zen garden", "forest stream"),
    "Relaxation": ("ocean sunset", "calm lake dusk", "meadow flowers", "forest stream"),
}
DEFAULT_SCENES = ("city lights night", "mountain landscape", "forest fog", "ocean sunset",
                  "night sky stars", "rain on window")
NOT_PHOTOS = re.compile(r"\b(map|flag|logo|diagram|coat of arms|stamp|poster|chart|plan|seal|banknote|"
                        r"document|scan|drawing|painting|svg)\b", re.IGNORECASE)


def _usable(photo):
    """Sharp, well-exposed, and not a scan or a flat graphic."""
    gray = np.asarray(photo.convert("L").resize((320, 180)), dtype=np.float32)
    detail = float(np.abs(np.diff(gray, axis=1)).mean() + np.abs(np.diff(gray, axis=0)).mean())
    return 30 < gray.mean() < 215 and gray.std() > 28 and 4 < detail < 40


def _download(info):
    """The photo's resized copy, or the original if the copy is refused. Bytes, or None."""
    from urllib.error import HTTPError

    for address in dict.fromkeys(filter(None, (info.get("thumburl"), info.get("url")))):
        try:
            with urlopen(Request(address, headers={"User-Agent": USER_AGENT}), timeout=15) as response:
                payload = response.read(8 * 1024 * 1024 + 1)
            if len(payload) <= 8 * 1024 * 1024:
                return payload
        except HTTPError as error:
            DOWNLOAD_ERRORS.append(f"HTTP {error.code}")
        except OSError as error:
            DOWNLOAD_ERRORS.append(type(error).__name__)
    return None


DOWNLOAD_ERRORS = []


def commons_photos(queries, limit=10, per_query=None):
    images, credits, seen = [], [], set()
    DOWNLOAD_ERRORS.clear()
    for query in queries:
        url = COMMONS + "?" + urlencode({
            "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6,
            "gsrsearch": f"filetype:bitmap {query}", "gsrlimit": 16, "prop": "imageinfo",
            "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 1280,
        })
        try:
            with urlopen(Request(url, headers={"User-Agent": USER_AGENT}), timeout=20) as response:
                pages = json.load(response).get("query", {}).get("pages", {})
        except OSError as error:
            print(f"Photo search failed: {error}", flush=True)
            continue
        taken = 0
        for page in sorted(pages.values(), key=lambda item: item.get("index", 0)):
            if page["pageid"] in seen or not page.get("imageinfo") or NOT_PHOTOS.search(page["title"]):
                continue
            info = page["imageinfo"][0]
            fields = info.get("extmetadata", {})
            license_name = fields.get("LicenseShortName", {}).get("value", "")
            if not (re.fullmatch(r"CC BY(?:-SA)? [0-9.]+(?: [A-Z]+)?", license_name)
                    or license_name.startswith(("CC0", "Public domain", "PD-"))):
                continue
            if info.get("mime") not in {"image/jpeg", "image/png"} or info.get("width", 0) < 900:
                continue
            if info["width"] < info.get("height", 0):
                continue
            payload = _download(info)
            if payload is None:
                continue
            try:
                with Image.open(io.BytesIO(payload)) as image:
                    photo = ImageOps.exif_transpose(image).convert("RGB")
            except (OSError, ValueError):
                continue
            if not _usable(photo):
                continue
            author = fields.get("Artist", {}).get("value", "")
            author = " ".join(html.unescape(re.sub(r"<[^>]*>", "", author)).split())[:180]
            name = page["title"].removeprefix("File:")
            images.append((photo, None, -1))
            credits.append((f"{name} ({author or 'see source'}, {license_name})", info["descriptionurl"]))
            seen.add(page["pageid"])
            taken = taken + 1
            if len(images) >= limit:
                return images, credits
            if per_query and taken >= per_query:
                break
    if DOWNLOAD_ERRORS:
        counts = {reason: DOWNLOAD_ERRORS.count(reason) for reason in DOWNLOAD_ERRORS}
        print(f"Photo downloads refused: {counts}", flush=True)
    return images, credits


def ethiopian_photos(seed):
    """Reviewed café, landmark, and landscape photography with source credits."""
    folder = Path(__file__).with_name("assets") / "ethiopian"
    records = json.loads((folder / "credits.json").read_text(encoding="utf-8"))
    frames, thumbnail_frames, credits = [], [], []
    # Open on coffee. Rotate the rest for different titles without changing the photo pool.
    offset = seed % (len(records) - 1)
    for name, credit, url, thumbnail in [records[0], *records[1 + offset:], *records[1:1 + offset]]:
        with Image.open(folder / name) as source:
            frame = (source.convert("RGB"), None, -1)
        frames.append(frame)
        credits.append((credit, url))
        if thumbnail:
            thumbnail_frames.append(frame)
    return frames, thumbnail_frames, credits


def _same_work(title, info):
    """TMDB answers any search; only use its stills when it found the work that was named."""
    wanted = terms(YEAR.sub("", title)) - {"the", "a", "an"}
    found = terms(info.get("title", "")) - {"the", "a", "an"}
    return bool(wanted) and wanted == found


def still_presentation(title, seed, seconds, chapters, output, scratch, *, ethiopian=False, image_query="",
                       purpose="General listening", extra_photos=True, mood=""):
    """(reel, text overlay, visual credits) from real photographs; writes the thumbnails."""
    info = None if ethiopian or image_query else lookup(title)
    if info and not _same_work(title, info):
        print(f"TMDB matched {info['title']!r}, not {title!r}; searching photos instead.", flush=True)
        info = None
    frames, credits, lead, lead_person = [], [], "", None
    if info and info.get("backdrops"):
        frames, lead_seen = tmdb_frames(info, scratch / "tmdb")
        credits = [(f"{info['title']} — TMDB stills", f"https://www.themoviedb.org/{info['kind']}/{info['id']}/images/backdrops")]
        if lead_seen and info["cast"]:
            lead = short_character(info["cast"][0]["character"])
            lead_person = 0
    thumbnail_frames = None
    if ethiopian:
        frames, thumbnail_frames, credits = ethiopian_photos(seed)
        if extra_photos:
            more, more_credits = commons_photos(ETHIOPIAN_QUERIES, limit=20, per_query=2)
            print(f"Added {len(more)} Commons photos to the {len(frames)} reviewed ones.", flush=True)
            frames, credits = frames + more, credits + more_credits
    elif len(frames) < 2:
        queries = [image_query] if image_query else [YEAR.sub("", title).strip(" ()[]")]
        frames, credits = commons_photos(queries)
        lead, lead_person = "", None
        if len(frames) < 6:
            # Titles like "City After Midnight" rarely name a photo. Try the mood, then scenes
            # that suit the purpose, a few photos from each so the slideshow varies.
            moods = [part.strip() for part in mood.split(",") if part.strip()][:2]
            broader = moods + list(SCENES.get(purpose, DEFAULT_SCENES))
            more, more_credits = commons_photos(broader, limit=12 - len(frames), per_query=3)
            print(f"Found {len(frames)} photos for the title; added {len(more)} from broader searches.", flush=True)
            frames, credits = frames + more, credits + more_credits
    if len(frames) < 2:
        if ethiopian:
            raise RuntimeError("Fewer than two usable still photos were found. Enter a descriptive image search.")
        # Never miss a day for want of photos: fall back to the moving colour field and
        # house-style thumbnails without photos.
        print("::warning::No usable photos were found; using the animated background instead.", flush=True)
        from scripts.ai_copy import FOR
        from scripts.ai_motion import art_thumbnails, gradient_loop
        from scripts.ai_text import PALETTE, headlines_for

        art_thumbnails(output, headlines_for(purpose, seed),
                       f"Cinematic music · for {FOR.get(purpose, 'listening').lower()}", seed)
        reel = gradient_loop(scratch / "background", seconds, PALETTE.get(purpose, "midnight"))
        text = text_timeline(title, "", chapters, seconds, scratch / "text", (WIDTH, HEIGHT))
        return reel, text, []
    ethiopian_headlines = {
        "Study": "ADDIS CAFÉ STUDY", "Work / Focus": "ADDIS CAFÉ FOCUS",
        "Walking": "ETHIO-JAZZ WALK", "Sleeping": "SLEEP TO TIZITA",
        "Running": "ETHIO-JAZZ RUN", "Workout": "ETHIO-JAZZ GROOVE",
        "Reading": "READ WITH TIZITA", "Relaxation": "ETHIO-JAZZ CALM",
        "Meditation": "QUIET TIZITA", "Gaming": "ETHIO-JAZZ PLAY",
    }
    if ethiopian:
        make_thumbnails(thumbnail_frames or frames, title, lead, output, seed, lead_person=lead_person,
                        first_headline=ethiopian_headlines.get(purpose, "ETHIO-JAZZ"))
    else:
        # The house style: a huge headline for the purpose over the mix's own photos.
        from scripts.ai_copy import FOR
        from scripts.ai_motion import art_thumbnails
        from scripts.ai_text import headlines_for

        words = headlines_for(purpose, seed)
        art_thumbnails(output, words, f"Cinematic music · for {FOR.get(purpose, 'listening').lower()}", seed,
                       photos=[frame[0] for frame in frames])
    hold = ETHIOPIAN_SECONDS if ethiopian else PHOTO_SECONDS
    reel = motion_slideshow(frames, scratch / "slideshow", seconds, seed, hold=hold)
    text = text_timeline(title, "", chapters, seconds, scratch / "text", (WIDTH, HEIGHT))
    return reel, text, credits
