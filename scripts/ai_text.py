"""Motivational typography for house mixes."""
from PIL import Image, ImageDraw

from soundtrack.common import HEIGHT, WIDTH, font
from scripts.ai_stills import slideshow

HEADLINES = (
    "FOCUS", "LOCK IN", "DEEP WORK", "BUILD MOMENTUM", "STAY READY",
    "KEEP GOING", "FIND YOUR FLOW", "SHOW UP", "MAKE IT COUNT", "FINISH STRONG",
)
MESSAGES = (
    "Pick one thing and start.", "Give this moment your full attention.",
    "Small steps still move you forward.", "Make the next minute count.",
    "Find a rhythm you can keep.", "Finish the task in front of you.",
    "Take a breath. Find your pace.", "Build momentum one step at a time.",
    "Give the hard part another try.", "Notice how far you’ve come.",
    "Return to what matters.", "Carry that momentum into the next task.",
)


def text_card(message, headline=False, title=""):
    background = (9, 13, 21)
    foreground = (248, 227, 161) if headline else (242, 243, 247)
    image = Image.new("RGB", (WIDTH, HEIGHT), background)
    draw = ImageDraw.Draw(image)
    for size in range(112 if headline else 66, 19, -2):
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


def text_presentation(output, scratch, seconds, title):
    for index, message in enumerate(HEADLINES):
        name = "thumbnail.jpg" if index == 0 else f"thumbnail-{index + 1}.jpg"
        text_card(message, headline=True).save(output / name, quality=94)
    cards = [(text_card(message, title=title), None, -1) for message in MESSAGES]
    return slideshow(cards, scratch, seconds, hold_seconds=8)
