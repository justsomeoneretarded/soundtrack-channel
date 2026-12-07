"""Generate original cues using a local ACE-Step server and render them as a video."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import random
import secrets
import shutil
import subprocess
import tempfile
import time
from urllib.request import build_opener, ProxyHandler, Request

import numpy as np
from PIL import Image, ImageDraw

from soundtrack.audio import loudness_filter, measure_loudness, prepare, write_mix
from soundtrack.common import FFMPEG, HEIGHT, RATE, WIDTH, font
from soundtrack.video import render_video
from soundtrack.metadata import write_ffmetadata

from scripts.ai_arrangement import order_passages

CPU_PREVIEW_SECONDS = 30
HOUR_CUES = 16
HOUR_CUE_SECONDS = 240
CPU_FORM = ("two contrasting sections, A then B. First half: introduce a distinct piano motif "
            "over evolving minor chords and a slow synth pulse. At the midpoint, bring in "
            "syncopated metallic percussion, a deeper bass line, and a countermelody. "
            "Vary the harmony, keep the rhythmic momentum through the final phrase")
SERVER = "http://127.0.0.1:8001"
DEFAULT_MOOD = "cinematic chamber ambient, felt piano, warm analog synths, soft strings, restrained percussion"
MOVEMENTS = ("quiet opening with sparse motifs", "steady pulse and gentle momentum",
             "wide harmonies and a fuller arrangement", "spacious reflective interlude",
             "gradual rise to a warm climax", "soft closing with a clear resolution")


class ACEStep:
    def __init__(self):
        self.opener = build_opener(ProxyHandler({}))
        token = os.environ.get("ACESTEP_API_KEY")
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}

    def post(self, path, body):
        request = Request(SERVER + path, json.dumps(body).encode(),
                          {**self.headers, "Content-Type": "application/json"})
        with self.opener.open(request, timeout=30) as response:
            result = json.load(response)
        if result.get("code") != 200:
            raise RuntimeError(f"ACE-Step rejected {path} (code {result.get('code')})")
        return result["data"]

    def generate(self, mood, movement, duration, destination, seed, timeout=900):
        task = self.post("/release_task", {
            "prompt": f"Original instrumental music, {mood}, {movement}, cohesive palette, no vocals",
            "lyrics": "[Instrumental]", "task_type": "text2music", "audio_duration": duration,
            "batch_size": 1, "audio_format": "wav", "use_random_seed": False, "seed": seed,
        })["task_id"]
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            rows = self.post("/query_result", {"task_id_list": [task]})
            if rows and rows[0]["status"] == 2:
                raise RuntimeError(f"ACE-Step generation failed for {destination.stem}")
            if rows and rows[0]["status"] == 1:
                result = json.loads(rows[0]["result"])
                path = result[0]["file"]
                if not path.startswith("/v1/audio?"):
                    raise RuntimeError("ACE-Step did not return a local audio endpoint")
                with self.opener.open(Request(SERVER + path, headers=self.headers), timeout=60) as response:
                    with destination.open("wb") as file:
                        shutil.copyfileobj(response, file)
                return
            time.sleep(5)
        raise TimeoutError(f"ACE-Step did not finish {destination.stem} within {timeout // 60} minutes")


def make_art(title, seed, output, backdrop, eclipse):
    y, x = np.mgrid[0:HEIGHT, 0:WIDTH]
    generator = np.random.default_rng(seed)
    color = np.array([59, 118, 130]) if seed % 2 else np.array([104, 67, 140])
    glow = np.exp(-((x - 930) / 400) ** 2 - ((y - 300) / 280) ** 2)
    image = Image.fromarray(np.uint8(np.clip([8, 13, 26] + glow[..., None] * color, 0, 255)))
    draw = ImageDraw.Draw(image, "RGBA")
    for x, y in generator.integers([0, 0], [WIDTH, HEIGHT], size=(180, 2)):
        draw.point((int(x), int(y)), fill=(208, 235, 248, 125))
    draw.text((76, 182), "ORIGINAL CINEMATIC MUSIC", font=font("DejaVuSans.ttf", 23),
              fill=(169, 220, 231))
    for size in range(66, 29, -2):
        face = font("DejaVuSans-Bold.ttf", size)
        lines = [""]
        for word in title.split():
            joined = (lines[-1] + " " + word).strip()
            if lines[-1] and face.getlength(joined) > 660:
                lines.append(word)
            else:
                lines[-1] = joined
        if len(lines) <= 4 and max(map(face.getlength, lines)) <= 660:
            break
    for index, line in enumerate(lines[:4]):
        while face.getlength(line) > 660:
            line = line[:-2] + "…"
        draw.text((72, 231 + index * (size + 8)), line, font=face, fill=(242, 245, 249))
    image.save(backdrop)
    rings = Image.new("RGBA", (480, 480))
    ring_draw = ImageDraw.Draw(rings)
    for radius in (135, 146, 170, 212):
        ring_draw.ellipse((240-radius, 240-radius, 240+radius, 240+radius),
                          outline=(173, 224, 240, 164 if radius == 135 else 82), width=2)
    ring_draw.ellipse((102, 233, 114, 245), fill=(173, 224, 240, 220))
    rings.save(eclipse)
    image.paste(rings, (694, 84), rings)
    image.save(output, quality=92)


def fingerprint(cue):
    # Decode to a fixed PCM representation so headers and metadata cannot hide duplicates.
    output = subprocess.run(FFMPEG + [
        "-i", str(cue), "-map", "0:a:0", "-ac", "2", "-ar", str(RATE),
        "-c:a", "pcm_s16le", "-f", "hash", "-hash", "sha256", "-",
    ], check=True, capture_output=True, text=True).stdout.strip()
    digest = output.removeprefix("SHA256=")
    if len(digest) != 64:
        raise RuntimeError("Could not fingerprint generated audio")
    return digest


def generate_unique(client, mood, movement, duration, cue, hashes, seeds, timeout=900):
    for _ in range(3):
        seed = secrets.randbelow(2**31 - 1)
        while seed in seeds:
            seed = secrets.randbelow(2**31 - 1)
        seeds.add(seed)
        client.generate(mood, movement, duration, cue, seed, timeout=timeout)
        digest = fingerprint(cue)
        if digest not in hashes:
            hashes.add(digest)
            return {"sha256": digest, "seed": seed}
        print("Duplicate cue detected, generating a replacement.", flush=True)
    raise RuntimeError("ACE-Step repeatedly returned a previously generated cue")


def read_batches(directory, hashes, seeds):
    cues, accepted = [], []
    for index in range(HOUR_CUES):
        batch = directory / f"ai-cue-{index}"
        cue = batch / "cue.wav"
        record = json.loads((batch / "cue.json").read_text(encoding="utf-8"))
        digest = fingerprint(cue)
        if digest != record["sha256"]:
            raise RuntimeError(f"Cue {index + 1} failed fingerprint verification")
        if digest in hashes or record["seed"] in seeds:
            raise RuntimeError(f"Cue {index + 1} duplicates a current or previously published cue")
        hashes.add(digest)
        seeds.add(record["seed"])
        cues.append(cue)
        accepted.append(record)
    return cues, accepted


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--title", required=True)
    parser.add_argument("--mood", default="")
    parser.add_argument("--minutes", type=int, choices=(5, 60), default=5)
    parser.add_argument("--cpu-preview", action="store_true", help="Generate one short cue on a CPU runner")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--cue-index", type=int, choices=range(HOUR_CUES), help="Generate one hosted batch")
    mode.add_argument("--assemble", type=Path, help="Assemble all hosted batch artifacts")
    parser.add_argument("--remaster", action="store_true", help="Re-render one exact, registered cue batch")
    parser.add_argument("--history", type=Path, required=True, help="Persistent fingerprint registry directory")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    title = " ".join(args.title.split())
    mood = " ".join(args.mood.split()) or DEFAULT_MOOD
    if not title or len(title) > 120 or len(mood) > 300:
        parser.error("Use a title of 1–120 characters and a mood of up to 300 characters.")

    seed = int.from_bytes(hashlib.sha256(title.encode()).digest()[:8], "big")
    count, cue_length = (3, 110) if args.minutes == 5 else (HOUR_CUES, HOUR_CUE_SECONDS)
    if args.cpu_preview:
        count, cue_length = 1, CPU_PREVIEW_SECONDS + 3
    if args.cpu_preview and (args.cue_index is not None or args.assemble):
        parser.error("Hosted batches use the one-hour mode.")
    if args.remaster and not args.assemble:
        parser.error("Remastering requires a complete previously registered batch.")
    if args.assemble:
        count = HOUR_CUES
        args.minutes = 60
    seconds = CPU_PREVIEW_SECONDS if args.cpu_preview else args.minutes * 60
    if not args.history.is_dir():
        parser.error("The persistent cue history directory must already exist.")
    history = [json.loads(path.read_text(encoding="utf-8"))
               for path in sorted(args.history.glob("*.json"))]
    seen_hashes = {cue["sha256"] for record in history for cue in record["cues"]}
    used_seeds = {cue["seed"] for record in history for cue in record["cues"]}
    accepted = []
    args.out.mkdir(parents=True, exist_ok=True)
    if args.cue_index is not None:
        movement = MOVEMENTS[args.cue_index * len(MOVEMENTS) // HOUR_CUES]
        record = generate_unique(ACEStep(), mood, movement, HOUR_CUE_SECONDS,
                                 args.out / "cue.wav", seen_hashes, used_seeds, timeout=7800)
        (args.out / "cue.json").write_text(json.dumps(record), encoding="utf-8")
        return
    with tempfile.TemporaryDirectory(prefix="ace-music-") as directory:
        scratch = Path(directory)
        if args.remaster:
            cues, accepted = read_batches(args.assemble, set(), set())
            if not any(record["cues"] == accepted for record in history):
                raise RuntimeError("Remaster requires the exact cue batch from one registered playlist")
        elif args.assemble:
            cues, accepted = read_batches(args.assemble, seen_hashes, used_seeds)
        else:
            cues = []
            client = ACEStep()
            for index in range(count):
                print(f"Generating cue {index + 1}/{count}", flush=True)
                cue = scratch / f"Cue {index + 1:02}.wav"
                movement = CPU_FORM if args.cpu_preview else MOVEMENTS[index * len(MOVEMENTS) // count]
                accepted.append(generate_unique(client, mood, movement, cue_length, cue,
                                                seen_hashes, used_seeds))
                cues.append(cue)
        sources, passages, credits = prepare(cues, [(cue.stem, "") for cue in cues], scratch)
        if len(credits) != count:
            raise RuntimeError(f"ACE-Step returned {len(credits)} usable cues out of {count}")
        mix = scratch / "mix.pcm"
        if args.cpu_preview:
            # Keep the model's arrangement intact so the preview tests its musical structure.
            frames = seconds * RATE
            if len(sources[0]) < frames:
                raise RuntimeError("ACE-Step returned less than 30 seconds of audio")
            sources[0][:frames].tofile(mix)
        else:
            ordered, available = order_passages(sources, passages)
            if available < seconds * RATE:
                raise RuntimeError("Generated audio is too short for a mix without repeats after trimming quiet gaps")
            timeline = write_mix(mix, sources, ordered, seconds,
                                 random.Random(accepted[0]["seed"]), style="album")
        chapter_list = [] if args.cpu_preview else [
            (start, f"Cue {index + 1:02}") for index, (start, _) in enumerate(timeline)
        ]
        metadata = write_ffmetadata(scratch / "chapters.txt", title, chapter_list, seconds) if chapter_list else None
        artwork = args.out / "thumbnail.jpg"
        backdrop, eclipse = scratch / "backdrop.png", scratch / "eclipse.png"
        make_art(title, seed, artwork, backdrop, eclipse)
        render_video(mix, None, backdrop, None, args.out / "original-music.mp4", seconds,
                     draft=False, audio_filter=loudness_filter(measure_loudness(mix)), metadata=metadata,
                     audio_fade_seconds=0.8 if args.cpu_preview else 5, eclipse=eclipse)

    if not args.remaster:
        record = args.history / f"{accepted[0]['seed']}.json"
        with record.open("x", encoding="utf-8") as file:
            json.dump({"cues": accepted}, file, indent=2)
            file.write("\n")

    length = f"{CPU_PREVIEW_SECONDS} Sec" if args.cpu_preview else f"{args.minutes} Min"
    suffix = f" | {length} Original Cinematic Music"
    (args.out / "youtube-title.txt").write_text(title[:100-len(suffix)].rstrip() + suffix + "\n",
                                                encoding="utf-8")
    chapter_text = "".join(
        f"{int(start) // 60}:{int(start) % 60:02} {label}\n" for start, label in chapter_list
    ) if len(chapter_list) >= 3 else ""
    (args.out / "youtube-description.txt").write_text(
        f"Original AI-generated instrumental music ({length.lower()}).\n\n"
        f"Mood and instrumentation: {mood}.\n\n"
        "Music generated with ACE-Step. Independent production with original abstract artwork.\n\n"
        + (f"Chapters\n{chapter_text}\n" if chapter_text else "")
        + "#CinematicMusic #InstrumentalMusic #AIMusic\n", encoding="utf-8")


if __name__ == "__main__":
    main()
