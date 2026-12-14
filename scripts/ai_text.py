"""Motivational typography for house mixes."""
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from soundtrack.common import HEIGHT, WIDTH, font
from scripts.ai_stills import slideshow

THUMBNAIL_ART = Path(__file__).with_name("assets") / "house-focus.jpg"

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


def make_thumbnails(output):
    with Image.open(THUMBNAIL_ART) as source:
        base = ImageOps.fit(source.convert("RGB"), (WIDTH, HEIGHT), centering=(0.5, 0.0))
    band_top = round(HEIGHT * 0.80)
    ImageDraw.Draw(base).rectangle((0, band_top, WIDTH, HEIGHT), fill="white")
    for index, message in enumerate(HEADLINES):
        image = base.copy()
        for size in range(75, 31, -2):
            face = font("DejaVuSans-Bold.ttf", size)
            if face.getlength(message) <= WIDTH * 0.84:
                break
        ImageDraw.Draw(image).text((WIDTH / 2, (band_top + HEIGHT) / 2), message,
                                  fill=(12, 12, 12), font=face, anchor="mm")
        name = "thumbnail.jpg" if index == 0 else f"thumbnail-{index + 1}.jpg"
        image.save(output / name, quality=94)


def text_presentation(output, scratch, seconds, title):
    make_thumbnails(output)
    cards = [(text_card(message, title=title), None, -1) for message in MESSAGES]
    return slideshow(cards, scratch, seconds, hold_seconds=8)
