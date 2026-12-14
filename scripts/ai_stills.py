"""Find actual still images and build the AI slideshow and matching thumbnails."""
import html
import io
import json
import math
from pathlib import Path
import re
import subprocess
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from PIL import Image, ImageOps

from soundtrack.common import FFMPEG, HEIGHT, WIDTH, YEAR
from soundtrack.thumbnails import make_thumbnails, short_character, tmdb_frames
from soundtrack.tmdb import lookup
from soundtrack.visuals import text_timeline

COMMONS = "https://commons.wikimedia.org/w/api.php"
USER_AGENT = "SoundtrackChannel/1.0 (https://github.com/justsomeoneretarded/soundtrack-channel)"
PHOTO_SECONDS = 15


def commons_photos(queries, limit=10):
    images, credits, seen = [], [], set()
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
        for page in sorted(pages.values(), key=lambda item: item.get("index", 0)):
            if page["pageid"] in seen or not page.get("imageinfo"):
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
            try:
                request = Request(info.get("thumburl") or info["url"], headers={"User-Agent": USER_AGENT})
                with urlopen(request, timeout=15) as response:
                    payload = response.read(8 * 1024 * 1024 + 1)
                if len(payload) > 8 * 1024 * 1024:
                    continue
                with Image.open(io.BytesIO(payload)) as image:
                    photo = ImageOps.exif_transpose(image).convert("RGB")
            except (OSError, ValueError):
                continue
            author = fields.get("Artist", {}).get("value", "")
            author = " ".join(html.unescape(re.sub(r"<[^>]*>", "", author)).split())[:180]
            name = page["title"].removeprefix("File:")
            images.append((photo, None, -1))
            credits.append((f"{name} ({author or 'see source'}, {license_name})", info["descriptionurl"]))
            seen.add(page["pageid"])
            if len(images) >= limit:
                return images, credits
    return images, credits


def slideshow(frames, scratch, seconds, *, hold_seconds=PHOTO_SECONDS, rotate=False):
    tiles = []
    for index, (image, _, _) in enumerate(frames):
        image_path = scratch / f"photo-{index}.jpg"
        clip = scratch / f"photo-{index}.mp4"
        ImageOps.fit(image, (WIDTH, HEIGHT), Image.Resampling.LANCZOS).save(image_path, quality=94)
        subprocess.run(FFMPEG + [
            "-loop", "1", "-framerate", "1", "-i", str(image_path), "-t", str(hold_seconds),
            "-c:v", "libx264", "-preset", "ultrafast", "-tune", "stillimage", "-threads", "2",
            "-pix_fmt", "yuv420p", str(clip),
        ], check=True)
        tiles.append(clip)
    playlist = scratch / "photos.ffconcat"
    count = math.ceil((seconds + 1) / hold_seconds)
    order = []
    for index in range(count):
        turn, position = divmod(index, len(tiles))
        candidate = (position + turn * 2) % len(tiles) if rotate else position
        order.append(tiles[candidate])
    playlist.write_text("ffconcat version 1.0\n" + "".join(
        f"file '{clip.name}'\n" for clip in order
    ), encoding="utf-8")
    reel = scratch / "photos.mp4"
    subprocess.run(FFMPEG + ["-f", "concat", "-safe", "1", "-i", str(playlist),
                             "-map", "0:v:0", "-c:v", "copy", str(reel)], check=True)
    return reel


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


def still_presentation(title, seed, seconds, chapters, output, scratch, *, ethiopian=False, image_query="", purpose="General listening"):
    info = None if ethiopian or image_query else lookup(title)
    frames, credits, lead, lead_person = [], [], "", None
    if info and info.get("backdrops"):
        frames, lead_seen = tmdb_frames(info, scratch / "tmdb")
        credits = [(f"{info['title']} — TMDB stills", f"https://www.themoviedb.org/{info['kind']}/{info['id']}/images/backdrops")]
        if lead_seen and info["cast"]:
            lead = short_character(info["cast"][0]["character"])
            lead_person = 0
    if ethiopian:
        frames, thumbnail_frames, credits = ethiopian_photos(seed)
    elif len(frames) < 2:
        queries = [image_query] if image_query else [YEAR.sub("", title).strip(" ()[]")]
        frames, credits = commons_photos(queries)
        lead, lead_person = "", None
    if len(frames) < 2:
        raise RuntimeError("Fewer than two usable still photos were found. Enter a descriptive image search.")
    ethiopian_headlines = {
        "Study": "ADDIS CAFÉ STUDY", "Work / Focus": "ADDIS CAFÉ FOCUS",
        "Walking": "ETHIO-JAZZ WALK", "Sleeping": "SLEEP TO TIZITA",
        "Running": "ETHIO-JAZZ RUN", "Workout": "ETHIO-JAZZ GROOVE",
    }
    make_thumbnails(thumbnail_frames if ethiopian else frames, title, lead, output, seed, lead_person=lead_person,
                    first_headline=ethiopian_headlines.get(purpose, "ETHIO-JAZZ") if ethiopian else None)
    reel = slideshow(frames, scratch, seconds, hold_seconds=21 if ethiopian else PHOTO_SECONDS, rotate=ethiopian)
    text = text_timeline(title, "", chapters, seconds, scratch / "text", (WIDTH, HEIGHT))
    return reel, text, credits
