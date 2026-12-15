"""Moving pictures for the AI mixes: slow pan-and-zoom slideshows, an animated background,
fading message cards, and original thumbnail artwork.
"""
import math
from pathlib import Path
import random
import subprocess

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

from soundtrack.common import FFMPEG, HEIGHT, WIDTH
from soundtrack.thumbnails import display_font
from soundtrack.visuals import typeface, write_timeline

FPS = 24
DISSOLVE = 1.6
PHOTOS_PER_CHUNK = 6
EDGE_FADE = 0.6
BACKGROUND_PERIOD = 120  # Seconds before the animated background repeats seamlessly.

# --------------------------------------------------------------------------- slideshow


def _moves(count, rng):
    """Alternate zoom in, zoom out and slow pans so neighbouring photos move differently."""
    kinds = ["in", "out", "left", "right", "in-left", "out-right"]
    rng.shuffle(kinds)
    return [kinds[index % len(kinds)] for index in range(count)]


def _zoompan(kind, frames):
    """zoompan expressions for one photo. Input is 2560x1440, output 1280x720."""
    n = max(1, frames - 1)
    zoom = {"in": f"1+0.12*on/{n}", "out": f"1.12-0.12*on/{n}", "left": "1.1", "right": "1.1",
            "in-left": f"1.04+0.08*on/{n}", "out-right": f"1.12-0.08*on/{n}"}[kind]
    centre_x, centre_y = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    x = {"left": f"(iw-iw/zoom)*(1-on/{n})", "right": f"(iw-iw/zoom)*on/{n}",
         "in-left": f"(iw-iw/zoom)*(0.7-0.4*on/{n})", "out-right": f"(iw-iw/zoom)*(0.3+0.4*on/{n})"}.get(kind, centre_x)
    return f"zoompan=z='{zoom}':x='{x}':y='{centre_y}':d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS}"


def _chunk(images, kinds, hold, output):
    frames = round(hold * FPS)
    inputs, graph = [], []
    for index, (image, kind) in enumerate(zip(images, kinds)):
        inputs += ["-i", str(image)]
        graph.append(f"[{index}:v]{_zoompan(kind, frames)},setsar=1,format=yuv420p,settb=1/{FPS}[s{index}]")
    layer, elapsed = "s0", hold
    for index in range(1, len(images)):
        graph.append(f"[{layer}][s{index}]xfade=transition=fade:duration={DISSOLVE}:"
                     f"offset={elapsed - DISSOLVE:.3f}[x{index}]")
        layer, elapsed = f"x{index}", elapsed + hold - DISSOLVE
    graph.append(f"[{layer}]fade=t=in:st=0:d={EDGE_FADE},fade=t=out:st={elapsed - EDGE_FADE:.3f}:d={EDGE_FADE}[v]")
    subprocess.run(FFMPEG + [*inputs, "-filter_complex", ";".join(graph), "-map", "[v]", "-an",
                             "-t", f"{elapsed:.3f}", "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast",
                             "-crf", "19", "-g", str(FPS * 2), "-pix_fmt", "yuv420p", str(output)], check=True)
    return elapsed


def _fill(chunks, seconds, seed, scratch, name):
    """Loop the chunks in a fresh order each pass (never the same chunk twice in a row).

    Joined clips come out slightly shorter than their measured lengths, which adds up over
    an hour, so the result is measured and extended until it covers `seconds`.
    """
    from soundtrack.common import media_duration

    margin, reel = 2.0, scratch / f"{name}.mp4"
    for _ in range(4):
        rng, order, total = random.Random(seed), [], 0.0
        while total < seconds + margin:
            batch = list(range(len(chunks)))
            if order:
                rng.shuffle(batch)
                if len(batch) > 1 and batch[0] == order[-1]:
                    batch.append(batch.pop(0))
            for index in batch:
                order.append(index)
                total += chunks[index][1]
                if total >= seconds + margin:
                    break
        listing = scratch / f"{name}.ffconcat"
        listing.write_text("ffconcat version 1.0\n" + "".join(
            f"file '{chunks[index][0].as_posix()}'\n" for index in order), encoding="utf-8")
        subprocess.run(FFMPEG + ["-f", "concat", "-safe", "0", "-i", str(listing), "-map", "0:v:0",
                                 "-c:v", "copy", "-t", str(seconds + 1), str(reel)], check=True)
        length = media_duration(reel, stream="v:0") or 0.0
        if length >= seconds + 0.5:
            return reel
        margin += seconds + 1.5 - length
    raise RuntimeError(f"The picture came out {length:.1f}s long, short of {seconds}s")


def motion_slideshow(frames, scratch, seconds, seed, hold=14.0):
    """Photos with a slow pan or zoom each, joined by dissolves, looped to fill `seconds`.

    frames: [(PIL image, face box or None, person)]. Returns the reel path.
    """
    scratch = Path(scratch)
    scratch.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    images = []
    for index, (image, _, _) in enumerate(frames):
        path = scratch / f"kb-{index:02d}.jpg"
        # Twice the output size, so slow moves land on whole pixels and don't shimmer.
        ImageOps.fit(image.convert("RGB"), (WIDTH * 2, HEIGHT * 2), Image.Resampling.LANCZOS,
                     centering=(0.5, 0.45)).save(path, quality=92)
        images.append(path)
    order = list(range(len(images)))
    rng.shuffle(order)
    if len(order) > PHOTOS_PER_CHUNK and len(order) % PHOTOS_PER_CHUNK == 1:
        order.append(order[0])  # A lone leftover photo would play without dissolves.
    chunks = []
    for start in range(0, len(order), PHOTOS_PER_CHUNK):
        group = [images[index] for index in order[start:start + PHOTOS_PER_CHUNK]]
        output = scratch / f"kb-chunk-{len(chunks):02d}.mp4"
        chunks.append((output, _chunk(group, _moves(len(group), rng), hold, output)))
    return _fill(chunks, seconds, seed, scratch, "slideshow")


# --------------------------------------------------------------------------- animated background

PALETTES = {
    "teal": ((8, 46, 52), (6, 20, 34), (34, 150, 140), (60, 90, 160)),
    "violet": ((36, 16, 54), (10, 9, 28), (170, 60, 140), (70, 60, 190)),
    "amber": ((52, 28, 12), (18, 10, 8), (210, 120, 50), (150, 60, 50)),
    "midnight": ((12, 24, 64), (5, 8, 20), (60, 120, 220), (40, 170, 190)),
    "forest": ((14, 48, 30), (5, 18, 12), (90, 190, 110), (40, 120, 130)),
}


def gradient_loop(scratch, seconds, palette="teal", period=None, size=(320, 180)):
    """A slowly drifting colour field that loops seamlessly every `period` seconds.

    Soft glows move on closed paths whose periods divide `period`, so the last frame flows
    into the first. Drawn small and scaled up by the compositor: smooth fields need no detail.
    """
    period = period or BACKGROUND_PERIOD
    scratch = Path(scratch)
    scratch.mkdir(parents=True, exist_ok=True)
    top, bottom, glow_a, glow_b = (np.array(color, np.float32) for color in PALETTES[palette])
    width, height = size
    y, x = np.mgrid[0:height, 0:width].astype(np.float32)
    x /= width
    y /= height
    base = top * (1 - y[..., None]) + bottom * y[..., None]
    loop = scratch / f"background-{palette}.mp4"
    process = subprocess.Popen(FFMPEG + ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{height}",
                                         "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "veryfast",
                                         "-crf", "16", "-pix_fmt", "yuv420p", "-g", str(FPS * 4), str(loop)],
                               stdin=subprocess.PIPE)
    for frame in range(period * FPS):
        t = 2 * math.pi * frame / (period * FPS)
        image = base.copy()
        for color, (cx, cy, rx, ry, speed, spread, strength) in (
                (glow_a, (0.3, 0.4, 0.22, 0.18, 1, 0.09, 0.55)),
                (glow_b, (0.7, 0.6, 0.2, 0.2, 2, 0.12, 0.45)),
                (glow_a, (0.55, 0.3, 0.3, 0.12, 3, 0.06, 0.3))):
            px, py = cx + rx * math.cos(speed * t), cy + ry * math.sin(speed * t + 0.7)
            weight = np.exp(-(((x - px) * 1.78) ** 2 + (y - py) ** 2) / spread) * strength
            image += (color - image) * weight[..., None]
        process.stdin.write(np.clip(image, 0, 255).astype(np.uint8).tobytes())
    process.stdin.close()
    if process.wait():
        raise RuntimeError("Could not render the animated background")
    return _fill([(loop, float(period))], seconds, 0, scratch, f"background-{palette}-filled")


# --------------------------------------------------------------------------- message cards

INK = (246, 245, 232)


def _wrap(text, face, width):
    words, lines = text.split(), [""]
    for word in words:
        trial = f"{lines[-1]} {word}".strip()
        if face.getlength(trial) <= width or not lines[-1]:
            lines[-1] = trial
        else:
            lines.append(word)
    return lines


def _splits(words, lines):
    """Every way to break `words` into `lines` non-empty lines, in order."""
    if lines == 1:
        yield [" ".join(words)]
        return
    for cut in range(1, len(words) - lines + 2):
        for rest in _splits(words[cut:], lines - 1):
            yield [" ".join(words[:cut]), *rest]


def big_layout(text, font, width, height, max_lines=3, leading=1.02, largest=240, smallest=40):
    """The line breaks and size that make `text` as large as possible inside width x height.

    font(size) returns a font. Tries one to `max_lines` lines and every break between words,
    so a short message runs edge to edge in one line and a longer one stacks in two or three.
    """
    words, best = text.split(), None
    for count in range(1, min(max_lines, len(words)) + 1):
        for lines in _splits(words, count):
            probe = font(100)
            widest = max(probe.getlength(line) for line in lines)
            size = min(largest, int(100 * width / max(widest, 1)), int(height / (count * leading)))
            # Each extra line must win clearly, so short messages stay on one wide line.
            score = size * 0.85 ** (count - 1)
            if best is None or score > best[0]:
                best = (score, size, lines)
    _, size, lines = best
    return font(max(smallest, size)), lines


ACCENT = (255, 196, 84)


def message_card(message, label="", size=(WIDTH, HEIGHT), accent=ACCENT):
    """The message as large as the screen allows, in heavy capitals with the last line in
    the accent colour, a soft shadow, and the mix's title small at the bottom."""
    width, height = size
    layer = Image.new("RGBA", size)
    draw = ImageDraw.Draw(layer)
    # A short height budget pushes the text into fewer, wider lines that run edge to edge.
    face, lines = big_layout(message.upper(), lambda points: typeface("Black", points),
                             width * 0.92, height * 0.56, largest=270)
    line_height = face.size * 1.02
    top = (height - line_height * len(lines)) / 2 - height * 0.03
    for index, line in enumerate(lines):
        color = accent if len(lines) > 1 and index == len(lines) - 1 else INK
        draw.text((width / 2, top + line_height * (index + 0.5)), line, fill=(*color, 255), font=face, anchor="mm")
    if label:
        small = typeface("SemiBold", 17)
        draw.text((width / 2, height * 0.92), " ".join(label.upper()), fill=(*INK, 140), font=small, anchor="mm")
    alpha = layer.getchannel("A").filter(ImageFilter.GaussianBlur(18))
    shadow = Image.new("RGBA", size, (0, 0, 0, 0))
    shadow.putalpha(alpha.point(lambda value: int(value * 0.6)))
    return Image.alpha_composite(shadow, layer)


def message_timeline(messages, seconds, scratch, label="", fade=1.0, steps=8):
    """ffconcat list that shows each message for an equal share of the video, with fades."""
    scratch = Path(scratch)
    scratch.mkdir(parents=True, exist_ok=True)
    blank = scratch / "blank.png"
    Image.new("RGBA", (WIDTH, HEIGHT)).save(blank)
    dwell = seconds / len(messages)
    entries = [(0.0, blank)]
    step_time = fade / steps
    for index, message in enumerate(messages):
        start, end = index * dwell + 1.5, (index + 1) * dwell - 1.0
        if end - start < 2 * fade + 2:
            continue
        card = message_card(message, label)
        levels = []
        for step in range(1, steps + 1):
            path = scratch / f"message-{index:03d}-{step}.png"
            faded = card.copy()
            faded.putalpha(card.getchannel("A").point(lambda value, level=step / steps: int(value * level)))
            faded.save(path)
            levels.append(path)
        entries += [(start + step * step_time, path) for step, path in enumerate(levels)]
        entries += [(end - fade + step * step_time, path) for step, path in enumerate(reversed(levels))]
        entries.append((end, blank))
    return write_timeline(sorted(entries, key=lambda entry: entry[0]), seconds, scratch / "messages.ffconcat")


# --------------------------------------------------------------------------- original thumbnails


def _glow(size, centre, radius, color, strength):
    width, height = size
    y, x = np.mgrid[0:height, 0:width].astype(np.float32)
    weight = np.exp(-(((x - centre[0]) ** 2 + (y - centre[1]) ** 2) / (2 * radius ** 2))) * strength
    return weight[..., None] * np.array(color, np.float32)


def _motif(draw, kind, rng, accent, size):
    width, height = size
    if kind == "rings":
        cx, cy = width * rng.uniform(0.62, 0.78), height * rng.uniform(0.42, 0.58)
        for index in range(9):
            radius = 60 + index * 46
            alpha = max(20, 150 - index * 15)
            draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), outline=(*accent, alpha), width=2)
    elif kind == "bars":
        count, gap = 56, 6
        bar = (width - (count + 1) * gap) / count
        phase = rng.uniform(0, 6)
        for index in range(count):
            level = 0.25 + 0.75 * abs(math.sin(index * 0.23 + phase) * math.cos(index * 0.071 + phase / 2))
            top = height - 40 - level * height * 0.2
            x = gap + index * (bar + gap)
            draw.rounded_rectangle((x, top, x + bar, height - 40), radius=3, fill=(*accent, 140))
    else:  # waves
        for line in range(7):
            amplitude, offset = 22 + line * 6, height * 0.8 + line * 10
            phase = line * 0.6 + rng.uniform(0, 0.4)
            points = [(x, offset + amplitude * math.sin(x / 140 + phase)) for x in range(0, width + 8, 8)]
            draw.line(points, fill=(*accent, 170 - line * 18), width=2)


def _photo_backdrop(photo, size):
    """A photo dimmed and vignetted so the headline reads on top of it."""
    fitted = ImageOps.fit(photo.convert("RGB"), size, Image.Resampling.LANCZOS, centering=(0.5, 0.45))
    pixels = np.asarray(fitted, np.float32) * 0.5
    y, x = np.mgrid[0:size[1], 0:size[0]].astype(np.float32)
    distance = np.sqrt(((x / size[0] - 0.5) * 1.6) ** 2 + ((y / size[1] - 0.5) * 1.4) ** 2)
    pixels *= np.clip(1.15 - distance * 0.7, 0.35, 1.0)[..., None]
    return Image.fromarray(np.uint8(np.clip(pixels, 0, 255))).convert("RGBA")


def art_thumbnails(out, headlines, subline, seed=0, count=10, palettes=None, photos=None):
    """Thumbnails led by a huge headline: over a colour field with faint shapes (house), or
    over a dimmed photo (cinematic). Every version differs in background and words.
    """
    out = Path(out)
    rng = random.Random(seed)
    palettes = list(palettes or PALETTES)
    rng.shuffle(palettes)
    motifs = ["rings", "waves"]  # Bars ran into the bottom line of text.
    paths = []
    for index in range(count):
        top, bottom, glow_a, glow_b = PALETTES[palettes[index % len(palettes)]]
        size = (1280, 720)
        y = np.linspace(0, 1, size[1], dtype=np.float32)[:, None, None]
        pixels = np.array(top, np.float32) * (1 - y) + np.array(bottom, np.float32) * y
        pixels = np.broadcast_to(pixels, (size[1], size[0], 3)).copy()
        pixels += _glow(size, (size[0] * 0.7, size[1] * 0.45), 260, glow_a, 0.55)
        pixels += _glow(size, (size[0] * 0.15, size[1] * 0.9), 220, glow_b, 0.35)
        image = Image.fromarray(np.uint8(np.clip(pixels, 0, 255))).convert("RGBA")
        art = Image.new("RGBA", size)
        accent = tuple(min(255, int(channel * 1.25 + 30)) for channel in glow_a)
        accent_ink = ACCENT
        if photos:
            image = _photo_backdrop(photos[index % len(photos)], size)  # The photo replaces the shapes.
        else:
            _motif(ImageDraw.Draw(art), motifs[(index + seed) % len(motifs)], rng, accent, size)
        # The shapes stay in the background so the headline carries the thumbnail.
        faded = art.copy()
        faded.putalpha(art.getchannel("A").point(lambda value: int(value * 0.55)))
        image = Image.alpha_composite(image, faded.filter(ImageFilter.GaussianBlur(1.2)))
        words = headlines[index % len(headlines)].upper()
        lettering = Image.new("RGBA", size)
        draw = ImageDraw.Draw(lettering)
        # As large as the frame allows: up to two lines across nearly the full width.
        face, lines = big_layout(words, lambda points: typeface("Black", points), size[0] * 0.9,
                                 size[1] * 0.62, max_lines=2, largest=330)
        line_height = face.size * 1.0
        top = size[1] * 0.45 - line_height * len(lines) / 2
        ink = (250, 248, 240, 255)
        for number, line in enumerate(lines):
            middle = top + line_height * (number + 0.5)
            if len(lines) > 1:
                color = (*accent_ink, 255) if number == len(lines) - 1 else ink
                draw.text((size[0] / 2, middle), line, font=face, fill=color, anchor="mm")
            elif " " in line:
                # One line: the last word takes the accent, like the second line elsewhere.
                head, last = line.rsplit(" ", 1)
                left = size[0] / 2 - face.getlength(line) / 2
                draw.text((left, middle), head + " ", font=face, fill=ink, anchor="lm")
                draw.text((left + face.getlength(head + " "), middle), last, font=face,
                          fill=(*accent_ink, 255), anchor="lm")
            else:
                draw.text((size[0] / 2, middle), line, font=face, fill=(*accent_ink, 255), anchor="mm")
        # The genre line sits small at the bottom.
        sub = display_font("geometric", 30, "SemiBold")
        sub_text = " ".join(subline.upper())
        draw.text((size[0] / 2, size[1] * 0.9), sub_text, font=sub, fill=(250, 248, 240, 220), anchor="mm")
        rule = size[1] * 0.9 - 30
        draw.line((size[0] / 2 - 40, rule, size[0] / 2 + 40, rule), fill=(*accent_ink, 230), width=3)
        halo = lettering.getchannel("A").filter(ImageFilter.GaussianBlur(22))
        shadow = Image.new("RGBA", size, (0, 0, 0, 0))
        shadow.putalpha(halo.point(lambda value: int(value * 0.7)))
        image = Image.alpha_composite(Image.alpha_composite(image, shadow), lettering).convert("RGB")
        path = out / ("thumbnail.jpg" if index == 0 else f"thumbnail-{index + 1}.jpg")
        image.save(path, quality=94)
        paths.append(path)
    return paths

