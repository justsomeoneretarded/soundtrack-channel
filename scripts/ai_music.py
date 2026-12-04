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

CPU_PREVIEW_SECONDS = 30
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

    def generate(self, mood, movement, duration, destination, seed):
        task = self.post("/release_task", {
            "prompt": f"Original instrumental music, {mood}, {movement}, cohesive palette, no vocals",
            "lyrics": "[Instrumental]", "task_type": "text2music", "audio_duration": duration,
            "batch_size": 1, "audio_format": "wav", "use_random_seed": False, "seed": seed,
        })["task_id"]
        deadline = time.monotonic() + 900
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
        raise TimeoutError(f"ACE-Step did not finish {destination.stem} within 15 minutes")


def make_art(title, seed, output):
    y, x = np.mgrid[0:HEIGHT, 0:WIDTH]
    generator = np.random.default_rng(seed)
    color = np.array([59, 118, 130]) if seed % 2 else np.array([104, 67, 140])
    glow = np.exp(-((x - 930) / 400) ** 2 - ((y - 300) / 280) ** 2)
    image = Image.fromarray(np.uint8(np.clip([8, 13, 26] + glow[..., None] * color, 0, 255)))
    draw = ImageDraw.Draw(image, "RGBA")
    for x, y in generator.integers([0, 0], [WIDTH, HEIGHT], size=(180, 2)):
        draw.point((int(x), int(y)), fill=(208, 235, 248, 125))
    for radius in (135, 146, 170, 212):
        draw.ellipse((930-radius, 325-radius, 930+radius, 325+radius),
                     outline=(173, 224, 240, 126 if radius == 135 else 62), width=2)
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
    image.save(output, quality=92)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--title", required=True)
    parser.add_argument("--mood", default="")
    parser.add_argument("--minutes", type=int, choices=(5, 60), default=5)
    parser.add_argument("--cpu-preview", action="store_true", help="Generate one short cue on a CPU runner")
    parser.add_argument("--history", type=Path, required=True, help="Persistent fingerprint registry directory")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    title = " ".join(args.title.split())
    mood = " ".join(args.mood.split()) or DEFAULT_MOOD
    if not title or len(title) > 120 or len(mood) > 300:
        parser.error("Use a title of 1–120 characters and a mood of up to 300 characters.")

    seed = int.from_bytes(hashlib.sha256(title.encode()).digest()[:8], "big")
    count, cue_length = (3, 110) if args.minutes == 5 else (16, 240)
    if args.cpu_preview:
        count, cue_length = 1, CPU_PREVIEW_SECONDS + 3
    seconds = CPU_PREVIEW_SECONDS if args.cpu_preview else args.minutes * 60
    if not args.history.is_dir():
        parser.error("The persistent cue history directory must already exist.")
    history = [json.loads(path.read_text(encoding="utf-8"))
               for path in sorted(args.history.glob("*.json"))]
    seen_hashes = {cue["sha256"] for record in history for cue in record["cues"]}
    used_seeds = {cue["seed"] for record in history for cue in record["cues"]}
    accepted = []
    client = ACEStep()
    args.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ace-music-") as directory:
        scratch = Path(directory)
        cues = []
        for index in range(count):
            print(f"Generating cue {index + 1}/{count}", flush=True)
            cue = scratch / f"Cue {index + 1:02}.wav"
            movement = CPU_FORM if args.cpu_preview else MOVEMENTS[index * len(MOVEMENTS) // count]
            for _ in range(3):
                cue_seed = secrets.randbelow(2**31 - 1)
                while cue_seed in used_seeds:
                    cue_seed = secrets.randbelow(2**31 - 1)
                used_seeds.add(cue_seed)
                client.generate(mood, movement, cue_length, cue, cue_seed)
                # Compare decoded PCM, independent of file headers or metadata.
                digest = subprocess.run(FFMPEG + [
                    "-i", str(cue), "-map", "0:a:0", "-ac", "2", "-ar", str(RATE),
                    "-f", "hash", "-hash", "sha256", "-",
                ], check=True, capture_output=True, text=True).stdout.strip().removeprefix("SHA256=")
                if len(digest) != 64:
                    raise RuntimeError("Could not fingerprint generated audio")
                if digest in seen_hashes:
                    print("Duplicate cue detected, generating a replacement.", flush=True)
                    continue
                seen_hashes.add(digest)
                accepted.append({"sha256": digest, "seed": cue_seed})
                cues.append(cue)
                break
            else:
                raise RuntimeError("ACE-Step repeatedly returned a previously generated cue")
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
            # Album mode consumes each passage in order. Reserve the maximum overlap at
            # each cue boundary so the arranger cannot wrap back to earlier material.
            available = sum(p.end - p.start for p in passages) - 4 * RATE * (len(sources) - 1)
            if available < seconds * RATE:
                raise RuntimeError("Generated audio is too short for a mix without repeats")
            write_mix(mix, sources, passages, seconds, random.Random(accepted[0]["seed"]), style="album")
        artwork = args.out / "thumbnail.jpg"
        make_art(title, seed, artwork)
        render_video(mix, None, artwork, None, args.out / "original-music.mp4", seconds,
                     draft=False, audio_filter=loudness_filter(measure_loudness(mix)),
                     audio_fade_seconds=0.8 if args.cpu_preview else 5)

    record = args.history / f"{accepted[0]['seed']}.json"
    with record.open("x", encoding="utf-8") as file:
        json.dump({"cues": accepted}, file, indent=2)
        file.write("\n")

    length = f"{CPU_PREVIEW_SECONDS} Sec" if args.cpu_preview else f"{args.minutes} Min"
    suffix = f" | {length} Original Cinematic Music"
    (args.out / "youtube-title.txt").write_text(title[:100-len(suffix)].rstrip() + suffix + "\n",
                                                encoding="utf-8")
    (args.out / "youtube-description.txt").write_text(
        f"Original AI-generated instrumental music ({length.lower()}).\n\n"
        f"Mood and instrumentation: {mood}.\n\n"
        "Music generated with ACE-Step. Independent production with original abstract artwork.\n\n"
        "#CinematicMusic #InstrumentalMusic #AIMusic\n", encoding="utf-8")


if __name__ == "__main__":
    main()
