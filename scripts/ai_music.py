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

from soundtrack.audio import loudness_filter, measure_loudness, prepare, write_mix
from soundtrack.common import FFMPEG, RATE
from soundtrack.video import render_video
from soundtrack.metadata import write_ffmetadata

from scripts.ai_arrangement import order_passages, rhythmic_overlap
from scripts.ai_visuals import film_presentation
from scripts.ai_presets import ETHIOPIAN_BRIEF, PURPOSES, direct_movement
from scripts.ai_stills import still_presentation
from scripts.ai_text import text_presentation
from scripts.ai_quality import LOUDNESS, PACE, audit_mix, check_cue, protect_peaks, same_cue, signature

CPU_PREVIEW_SECONDS = 30
SHORT_CUES = 3
SHORT_CUE_SECONDS = 110
HOUR_CUES = 16
LONG_CUES = 19
AI_LOUDNESS_TARGET = -11
HOUR_CUE_SECONDS = 240
CPU_FORM = ("clear A/B form in thirty seconds: A presents a four-note motif over changing "
            "minor ninth and suspended chords; B adds a syncopated drum pattern, moving bass "
            "and a contrasting countermelody. Vary the voicings, accents and orchestration")
SERVER = "http://127.0.0.1:8001"
DEFAULT_MOOD = "cinematic chamber ambient, felt piano, warm analog synths, soft strings, restrained percussion"
MOVEMENTS = (
    "A–B–A form; open with a memorable motif and pedal tone, then reharmonize the motif over moving bass",
    "interlocking syncopation and a pulsing bass ostinato; introduce a new melody with call and response",
    "contrasting bridge with chromatic inner voices and evolving chord inversions, then reprise the opening",
    "half-time middle section; change the rhythmic accents and develop the theme with a countermelody",
    "layered climactic section; build from polyrhythmic percussion and rising harmony to a full ensemble",
    "reprise and coda; transform the theme, thin the texture in stages, resolve on a clear final cadence",
)
CONTRASTS = ("use suspended and added-note voicings", "trade the motif between lead instruments",
             "change the bass pattern and drum accents between sections", "vary dynamics with a contrasting bridge")


def cue_movement(index, count):
    if count == SHORT_CUES:
        phases = (MOVEMENTS[0], MOVEMENTS[1], MOVEMENTS[-1])
        phase = phases[index]
    else:
        phase = MOVEMENTS[index * len(MOVEMENTS) // count]
    return f"{phase}; {CONTRASTS[index % len(CONTRASTS)]}; introduce a new idea before repeating a phrase"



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

    def generate(self, mood, movement, duration, destination, seed, timeout=900, *, bpm=None, meter=None):
        request = {
            "prompt": f"Original instrumental music, {mood}, {movement}, cohesive palette, no vocals",
            "lyrics": "[Instrumental]", "task_type": "text2music", "audio_duration": duration,
            "batch_size": 1, "audio_format": "wav", "use_random_seed": False, "seed": seed,
        }
        if bpm is not None:
            request["bpm"] = bpm
        if meter:
            request["time_signature"] = meter
        task = self.post("/release_task", request)["task_id"]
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


def generate_unique(client, mood, movement, duration, cue, known, purpose, *,
                    house=False, ethiopian=False, timeout=900):
    used_seeds = {record["seed"] for record in known}
    tempo = PACE.get(purpose)
    bpm = round(sum(tempo) / 2) if tempo else 120 if house and purpose not in {"Sleeping", "Meditation"} else None
    meter = "6" if ethiopian and not tempo else "4" if house else None
    backup = cue.with_name(f"{cue.stem}-alternate.wav")
    alternative, alternative_score = None, -1
    for attempt in range(3):
        seed = secrets.randbelow(2**31 - 1)
        while seed in used_seeds:
            seed = secrets.randbelow(2**31 - 1)
        used_seeds.add(seed)
        try:
            client.generate(mood, movement, duration, cue, seed, timeout=timeout, bpm=bpm, meter=meter)
            waves = check_cue(cue, purpose, house)
        except (OSError, RuntimeError):
            if alternative:
                backup.replace(cue)
                known.append(alternative)
                print("Alternate generation failed; keeping the usable first candidate.", flush=True)
                return alternative
            raise
        record = {"sha256": fingerprint(cue), "seed": seed, "signature": signature(cue),
                  "pulse": waves}
        if any(same_cue(record, previous) for previous in known):
            print("Duplicate or near-identical cue detected, generating a replacement.", flush=True)
            continue
        score = 0
        if bpm and waves:
            low, high = tempo or (bpm - 5, bpm + 5)
            score = sum(w["confidence"] >= 0.18 and w["bpm"] is not None
                        and any(low <= w["bpm"] * factor <= high for factor in (0.5, 1, 2))
                        for w in waves) / len(waves)
            if score < 0.7 and attempt == 0 and duration <= 110:
                cue.replace(backup)
                alternative, alternative_score = record, score
                print("Pulse coverage is low, generating one alternate cue.", flush=True)
                continue
        if alternative and score < alternative_score:
            backup.replace(cue)
            record = alternative
        backup.unlink(missing_ok=True)
        known.append(record)
        return record
    if alternative:
        backup.replace(cue)
        known.append(alternative)
        return alternative
    raise RuntimeError("ACE-Step repeatedly returned a previously generated cue")


def read_batches(directory, known, count, brief=None):
    cues, accepted = [], []
    for index in range(count):
        batch = directory / f"ai-cue-{index}"
        cue = batch / "cue.wav"
        record = json.loads((batch / "cue.json").read_text(encoding="utf-8"))
        digest = fingerprint(cue)
        if digest != record["sha256"]:
            raise RuntimeError(f"Cue {index + 1} failed fingerprint verification")
        if brief is not None and record.get("brief") != brief:
            raise RuntimeError(f"Cue {index + 1} was generated for a different brief or has no recovery metadata")
        if any(same_cue(record, previous) for previous in known):
            raise RuntimeError(f"Cue {index + 1} duplicates a current or previously published cue")
        known.append(record)
        cues.append(cue)
        accepted.append(record)
    return cues, accepted


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--title", required=True)
    parser.add_argument("--mood", default="")
    parser.add_argument("--purpose", choices=PURPOSES, default="General listening")
    parser.add_argument("--visual-mode", choices=("footage", "stills", "text"), default="footage")
    parser.add_argument("--profile", choices=("general", "ethiopian", "house"), default="general")
    parser.add_argument("--thumbnail-movie", default="Fight Club (1999)")
    parser.add_argument("--image-query", default="", help="Real photo search for still-image mode")
    parser.add_argument("--minutes", type=int, choices=(5, 60, 70))
    parser.add_argument("--cpu-preview", action="store_true", help="Generate one short cue on a CPU runner")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--cue-index", type=int, choices=range(LONG_CUES), help="Generate one hosted batch")
    mode.add_argument("--assemble", type=Path, help="Assemble all hosted batch artifacts")
    parser.add_argument("--remaster", action="store_true", help="Re-render one exact, registered cue batch")
    parser.add_argument("--clips", nargs="+", type=Path, help="Local video clips for the film reel")
    parser.add_argument("--history", type=Path, required=True, help="Persistent fingerprint registry directory")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    title = " ".join(args.title.split())
    custom_mood = " ".join(args.mood.split())
    image_query = " ".join(args.image_query.split())
    ethiopian = args.profile == "ethiopian"
    if ethiopian:
        args.visual_mode = "stills"
    palette = ETHIOPIAN_BRIEF if ethiopian else custom_mood or DEFAULT_MOOD
    house = args.profile == "house"
    if house:
        palette = ("original instrumental house, four-on-the-floor kick, syncopated bass, "
                   "offbeat hi-hats, evolving chord stabs and groove variations; no spoken words")
        if custom_mood:
            palette += f"; additional direction: {custom_mood}"
    if ethiopian and args.purpose in {"Sleeping", "Meditation"}:
        palette = palette.replace("melodic bass and hand percussion", "soft melodic bass and sustained textures")
    if ethiopian and custom_mood:
        palette += f"; additional direction: {custom_mood}"
    mood = f"{palette}; listening purpose: {PURPOSES[args.purpose]}"
    if not title or len(title) > 120 or len(custom_mood) > 300 or len(image_query) > 180:
        parser.error("Use a title of 1–120 characters a mood of up to 300 characters, and an image query of up to 180 characters.")

    seed = int.from_bytes(hashlib.sha256(title.encode()).digest()[:8], "big")
    if args.minutes is None:
        args.minutes = 60 if args.assemble or args.cue_index is not None else 5
    count, cue_length = ((SHORT_CUES, SHORT_CUE_SECONDS) if args.minutes == 5
                         else (HOUR_CUES if args.minutes == 60 else LONG_CUES, HOUR_CUE_SECONDS))
    if args.cpu_preview:
        count, cue_length = 1, CPU_PREVIEW_SECONDS + 3
    if args.cpu_preview and (args.cue_index is not None or args.assemble):
        parser.error("Hosted batches use the one-hour mode.")
    if args.remaster and not args.assemble:
        parser.error("Remastering requires a complete previously registered batch.")
    if args.cue_index is not None and args.cue_index >= count:
        parser.error(f"Cue index must be below {count} for this duration.")
    seconds = CPU_PREVIEW_SECONDS if args.cpu_preview else args.minutes * 60
    if not args.history.is_dir():
        parser.error("The persistent cue history directory must already exist.")
    history = [json.loads(path.read_text(encoding="utf-8"))
               for path in sorted(args.history.glob("*.json"))]
    known = [cue for record in history for cue in record["cues"]]
    brief = {"title": title, "mood": mood, "input_mood": custom_mood, "purpose": args.purpose,
             "profile": args.profile, "minutes": args.minutes}
    rhythmic = args.purpose in PACE or (house and args.purpose not in {"Sleeping", "Meditation"})
    target = LOUDNESS.get(args.purpose, AI_LOUDNESS_TARGET)
    accepted = []
    args.out.mkdir(parents=True, exist_ok=True)
    if args.cue_index is not None:
        movement = cue_movement(args.cue_index, count)
        record = generate_unique(ACEStep(), mood, direct_movement(movement, args.purpose), cue_length,
                                 args.out / "cue.wav", known, args.purpose,
                                 house=house, ethiopian=ethiopian, timeout=7800)
        record["brief"] = brief
        (args.out / "cue.json").write_text(json.dumps(record), encoding="utf-8")
        return
    with tempfile.TemporaryDirectory(prefix="ace-music-") as directory:
        scratch = Path(directory)
        if args.remaster:
            cues, accepted = read_batches(args.assemble, [], count)
            if not any(record["cues"] == accepted for record in history):
                raise RuntimeError("Remaster requires the exact cue batch from one registered playlist")
        elif args.assemble:
            cues, accepted = read_batches(args.assemble, known, count, brief)
        else:
            cues = []
            client = ACEStep()
            for index in range(count):
                print(f"Generating cue {index + 1}/{count}", flush=True)
                cue = scratch / f"Cue {index + 1:02}.wav"
                movement = CPU_FORM if args.cpu_preview else cue_movement(index, count)
                accepted.append(generate_unique(client, mood, direct_movement(movement, args.purpose),
                                                cue_length, cue,
                                                known, args.purpose,
                                                house=house, ethiopian=ethiopian))
                cues.append(cue)
        sources, passages, credits = prepare(cues, [(cue.stem, "") for cue in cues], scratch)
        if len(credits) != count:
            raise RuntimeError(f"ACE-Step returned {len(credits)} usable cues out of {count}")
        mix = scratch / "mix.pcm"
        timeline = [(0.0, 0)]
        if args.cpu_preview:
            # Keep the model's arrangement intact so the preview tests its musical structure.
            frames = seconds * RATE
            if len(sources[0]) < frames:
                raise RuntimeError("ACE-Step returned less than 30 seconds of audio")
            sources[0][:frames].tofile(mix)
        else:
            ordered, available = order_passages(sources, passages, args.purpose, rhythmic)
            if available < seconds * RATE:
                raise RuntimeError("Generated audio is too short for a mix without repeats after trimming quiet gaps")
            timeline = write_mix(mix, sources, ordered, seconds,
                                 random.Random(accepted[0]["seed"]), style="album",
                                 cue_overlap=rhythmic_overlap if rhythmic else None)
        chapter_list = [] if args.cpu_preview else [
            (start, f"Cue {index + 1:02}") for index, (start, _) in enumerate(timeline)
        ]
        metadata = write_ffmetadata(scratch / "chapters.txt", title, chapter_list, seconds) if chapter_list else None
        unique_visual_seconds = None
        if args.visual_mode == "text":
            reel, thumbnail_credit = text_presentation(
                args.out, scratch, seconds, args.thumbnail_movie)
            backdrop, text, visual_credits = None, None, [thumbnail_credit]
        elif args.visual_mode == "stills":
            reel, text, visual_credits = still_presentation(
                title, seed, seconds, chapter_list, args.out, scratch,
                ethiopian=ethiopian, image_query=image_query, purpose=args.purpose)
            backdrop = None
        else:
            reel, backdrop, text, visual_credits, unique_visual_seconds = film_presentation(
                title, seed, seconds, chapter_list, args.out, scratch, clips=args.clips)
        render_video(mix, reel, backdrop, text, args.out / "original-music.mp4", seconds,
                     draft=False, audio_filter=loudness_filter(measure_loudness(mix, target=target),
                                                     target=target, max_limiting=5.0),
                     metadata=metadata,
                     audio_fade_seconds=0.8 if args.cpu_preview else 5,
                     still_frames=args.visual_mode != "footage")

    video = args.out / "original-music.mp4"
    protect_peaks(video)
    audit_mix(video, timeline, args.purpose, house, target, args.out / "audio-quality.json",
              visual_seconds=unique_visual_seconds)

    if not args.remaster:
        record = args.history / f"{accepted[0]['seed']}.json"
        with record.open("x", encoding="utf-8") as file:
            json.dump({"run_id": os.environ.get("GITHUB_RUN_ID"), "cues": accepted}, file, indent=2)
            file.write("\n")

    length = f"{CPU_PREVIEW_SECONDS} Sec" if args.cpu_preview else f"{args.minutes} Min"
    genre = "Original Ethio-Jazz" if ethiopian else "Original Cinematic Music"
    if house:
        genre = "Original House Music"
    suffix = f" | {length} {genre}"
    (args.out / "youtube-title.txt").write_text(title[:100-len(suffix)].rstrip() + suffix + "\n",
                                                encoding="utf-8")
    chapter_text = "".join(
        f"{int(start) // 60}:{int(start) % 60:02} {label}\n" for start, label in chapter_list
    ) if len(chapter_list) >= 3 else ""
    source_heading = "Thumbnail source" if args.visual_mode == "text" else "Visual sources"
    visual_text = "\n".join(f"{name} — {url}" if url else name for name, url in visual_credits)
    imagery = {"stills": "a slideshow of still photographs", "footage": "film footage",
               "text": "motivational typography"}[args.visual_mode]
    tags = "#CinematicMusic #InstrumentalMusic #AIMusic"
    if ethiopian:
        tags = "#EthioJazz #Tizita #AIMusic"
    elif house:
        tags = "#HouseMusic #InstrumentalHouse #AIMusic"
    (args.out / "youtube-description.txt").write_text(
        f"Original AI-generated instrumental music ({length.lower()}).\n\n"
        f"For {args.purpose.lower()}. {mood}.\n\n"
        f"Music generated with ACE-Step. Independent edit featuring {imagery}.\n\n"
        + (f"Chapters\n{chapter_text}\n" if chapter_text else "")
        + (f"{source_heading}\n{visual_text}\n\n" if visual_text else "")
        + tags + "\n",
        encoding="utf-8")


if __name__ == "__main__":
    main()
