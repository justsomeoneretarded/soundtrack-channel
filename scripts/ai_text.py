"""Motivational typography for house mixes."""
from PIL import Image, ImageDraw, ImageEnhance, ImageOps

from soundtrack.common import HEIGHT, WIDTH
from soundtrack.thumbnails import frame_to_canvas, tmdb_frames
from soundtrack.tmdb import lookup
from soundtrack.visuals import typeface
from scripts.ai_stills import slideshow

HEADLINES = (
    "Deep focus", "Lock in", "Deep work", "One task", "Find your flow",
    "Stay present", "Tune out", "No distractions", "Back to work", "Keep your focus",
)
MESSAGES = (
    "Pick one thing and start.", "Give this task your full attention.",
    "Let the other tabs wait.", "Give yourself a few quiet minutes.",
    "Find a rhythm you can keep.", "Finish the task in front of you.",
    "Take a breath. Find your pace.", "Stay with the next small step.",
    "Give the hard part another try.", "Set distractions aside.",
    "Return to what matters.", "Carry that focus into the next task.",
)
INK = (246, 245, 232)


def teal_background(height):
    image = Image.new("RGB", (WIDTH, height))
    draw = ImageDraw.Draw(image)
    top, bottom = (9, 49, 53), (10, 25, 40)
    for row in range(height):
        fraction = row / max(1, height - 1)
        shade = tuple(round(a + (b - a) * fraction) for a, b in zip(top, bottom))
        draw.line((0, row, WIDTH - 1, row), fill=shade)
    return image


def text_card(message):
    image = teal_background(HEIGHT)
    draw = ImageDraw.Draw(image)
    for size in range(64, 19, -2):
        face = typeface("Medium", size)
        if face.getlength(message) <= WIDTH * 0.83:
            break
    draw.text((WIDTH / 2, HEIGHT / 2), message, fill=INK, font=face, anchor="mm")
    return image


def make_thumbnails(output, frames):
    band_top = round(HEIGHT * 0.78)
    band = teal_background(HEIGHT - band_top)
    for index, message in enumerate(HEADLINES):
        photo, face_box, _ = frames[index % len(frames)]
        crop, _ = frame_to_canvas(photo, face_box, "centre")
        still = ImageOps.fit(crop, (WIDTH, band_top), centering=(0.5, 0.26))
        still = ImageEnhance.Color(still).enhance(0.8)
        image = Image.new("RGB", (WIDTH, HEIGHT))
        image.paste(still, (0, 0))
        image.paste(band, (0, band_top))
        for size in range(84, 31, -2):
            face = typeface("Medium", size)
            if face.getlength(message) <= WIDTH * 0.85:
                break
        ImageDraw.Draw(image).text((WIDTH / 2, (band_top + HEIGHT) / 2), message,
                                  fill=INK, font=face, anchor="mm")
        name = "thumbnail.jpg" if index == 0 else f"thumbnail-{index + 1}.jpg"
        image.save(output / name, quality=94)


def text_presentation(output, scratch, seconds, thumbnail_movie):
    info = lookup(thumbnail_movie)
    if not info or not info["backdrops"]:
        raise RuntimeError(f"No official stills found for {thumbnail_movie!r}. Check TMDB_READ_TOKEN and the title/year.")
    stills, _ = tmdb_frames(info, scratch / "thumbnail-stills")
    faces = [frame for frame in stills if frame[1] is not None]
    if not faces:
        raise RuntimeError(f"No usable face was detected in the official stills for {thumbnail_movie!r}.")
    make_thumbnails(output, faces)
    cards = [(text_card(message), None, -1) for message in MESSAGES]
    reel = slideshow(cards, scratch, seconds, hold_seconds=8)
    source = (f"{info['title']} — TMDB movie stills",
              f"https://www.themoviedb.org/{info['kind']}/{info['id']}/images/backdrops")
    return reel, source
