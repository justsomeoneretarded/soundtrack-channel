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
from soundtrack.thumbnails import display_font, _fit as fit_display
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


def message_card(message, label="", size=(WIDTH, HEIGHT)):
    """A centred message with a soft shadow, and a small tracked label near the bottom."""
    width, height = size
    layer = Image.new("RGBA", size)
    draw = ImageDraw.Draw(layer)
    for points in range(64, 33, -2):
        face = typeface("Medium", points)
        lines = _wrap(message, face, width * 0.72)
        if len(lines) <= 2:
            break
    line_height = face.size * 1.25
    y = (height - line_height * len(lines)) / 2
    for line in lines:
        draw.text((width / 2, y + line_height / 2), line, fill=(*INK, 255), font=face, anchor="mm")
        y += line_height
    if label:
        small = typeface("Regular", 15)
        text = " ".join(label.upper())
        draw.text((width / 2, height * 0.9), text, fill=(*INK, 150), font=small, anchor="mm")
    alpha = layer.getchannel("A").filter(ImageFilter.GaussianBlur(14))
    shadow = Image.new("RGBA", size, (0, 0, 0, 0))
    shadow.putalpha(alpha.point(lambda value: int(value * 0.45)))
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


def art_thumbnails(out, headlines, subline, seed=0, count=10, palettes=None):
    """Original thumbnails: a colour field, a glow, one musical motif and two lines of type.

    No film stills or other people's artwork; every version differs in palette, motif and words.
    """
    out = Path(out)
    rng = random.Random(seed)
    palettes = list(palettes or PALETTES)
    rng.shuffle(palettes)
    motifs = ["rings", "bars", "waves"]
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
        _motif(ImageDraw.Draw(art), motifs[(index + seed) % len(motifs)], rng, accent, size)
        image = Image.alpha_composite(image, art.filter(ImageFilter.GaussianBlur(0.6)))
        words = headlines[index % len(headlines)].upper()
        lettering = Image.new("RGBA", size)
        draw = ImageDraw.Draw(lettering)
        head = fit_display("serif", words, size[0] * 0.56, 108, 54, 0.03)
        lines = _wrap(words, head, size[0] * 0.56)
        if len(lines) > 2:
            head = fit_display("serif", words, size[0] * 0.9, 80, 40, 0.03)
            lines = _wrap(words, head, size[0] * 0.56)
        x, y = 80, size[1] * 0.4 - len(lines) * head.size * 0.6
        for line in lines:
            draw.text((x, y), line, font=head, fill=(250, 248, 240, 255))
            y += head.size * 1.08
        sub = display_font("geometric", 30, "Regular")
        sub_text = " ".join(subline.upper())
        draw.line((x, y + 26, x + 48, y + 26), fill=(*accent, 230), width=3)
        draw.text((x, y + 44), sub_text, font=sub, fill=(250, 248, 240, 215))
        halo = lettering.getchannel("A").filter(ImageFilter.GaussianBlur(16))
        shadow = Image.new("RGBA", size, (0, 0, 0, 0))
        shadow.putalpha(halo.point(lambda value: int(value * 0.55)))
        image = Image.alpha_composite(Image.alpha_composite(image, shadow), lettering).convert("RGB")
        path = out / ("thumbnail.jpg" if index == 0 else f"thumbnail-{index + 1}.jpg")
        image.save(path, quality=94)
        paths.append(path)
    return paths

