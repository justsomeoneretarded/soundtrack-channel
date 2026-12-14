"""Motivational typography for house mixes."""
from PIL import Image, ImageDraw, ImageOps

from soundtrack.common import HEIGHT, WIDTH, font
from soundtrack.thumbnails import frame_to_canvas, tmdb_frames
from soundtrack.tmdb import lookup
from scripts.ai_stills import slideshow

HEADLINES = (
    "deep focus.", "lock in.", "deep work.", "build momentum.", "stay ready.",
    "keep going.", "find your flow.", "show up.", "make it count.", "finish strong.",
)
MESSAGES = (
    "Pick one thing and start.", "Give this moment your full attention.",
    "Small steps still move you forward.", "Make the next minute count.",
    "Find a rhythm you can keep.", "Finish the task in front of you.",
    "Take a breath. Find your pace.", "Build momentum one step at a time.",
    "Give the hard part another try.", "Notice how far you’ve come.",
    "Return to what matters.", "Carry that momentum into the next task.",
)


def text_card(message, title=""):
    background = (9, 13, 21)
    foreground = (242, 243, 247)
    image = Image.new("RGB", (WIDTH, HEIGHT), background)
    draw = ImageDraw.Draw(image)
    for size in range(66, 19, -2):
        face = font("DejaVuSans-Bold.ttf", size)
        if face.getlength(message) <= WIDTH * 0.83:
            break
    if title:
        heading = font("DejaVuSerif-Bold.ttf", 42)
        while heading.getlength(title) > WIDTH * 0.8 and len(title) > 2:
            title = title[:-2].rstrip() + "…"
        draw.text((WIDTH / 2, HEIGHT * 0.22), title, fill=(207, 212, 223), font=heading, anchor="mm")
    draw.text((WIDTH / 2, HEIGHT * (0.55 if title else 0.5)), message,
              fill=foreground, font=face, anchor="mm")
    return image


def make_thumbnails(output, frames):
    band_top = round(HEIGHT * 0.80)
    for index, message in enumerate(HEADLINES):
        photo, face_box, _ = frames[index % len(frames)]
        crop, _ = frame_to_canvas(photo, face_box, "centre")
        still = ImageOps.fit(ImageOps.grayscale(crop), (WIDTH, band_top), centering=(0.5, 0.26))
        image = Image.new("RGB", (WIDTH, HEIGHT), "white")
        image.paste(still.convert("RGB"), (0, 0))
        for size in range(75, 31, -2):
            face = font("DejaVuSans-Bold.ttf", size)
            if face.getlength(message) <= WIDTH * 0.84:
                break
        ImageDraw.Draw(image).text((WIDTH / 2, (band_top + HEIGHT) / 2), message,
                                  fill=(12, 12, 12), font=face, anchor="mm")
        name = "thumbnail.jpg" if index == 0 else f"thumbnail-{index + 1}.jpg"
        image.save(output / name, quality=94)


def text_presentation(output, scratch, seconds, title, thumbnail_movie):
    info = lookup(thumbnail_movie)
    if not info or not info["backdrops"]:
        raise RuntimeError(f"No official stills found for {thumbnail_movie!r}. Check TMDB_READ_TOKEN and the title/year.")
    stills, _ = tmdb_frames(info, scratch / "thumbnail-stills")
    faces = [frame for frame in stills if frame[1] is not None]
    if not faces:
        raise RuntimeError(f"No usable face was detected in the official stills for {thumbnail_movie!r}.")
    make_thumbnails(output, faces)
    cards = [(text_card(message, title=title), None, -1) for message in MESSAGES]
    reel = slideshow(cards, scratch, seconds, hold_seconds=8)
    source = (f"{info['title']} — TMDB movie stills",
              f"https://www.themoviedb.org/{info['kind']}/{info['id']}/images/backdrops")
    return reel, source
