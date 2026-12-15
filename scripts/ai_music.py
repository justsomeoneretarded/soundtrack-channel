"""Generate original cues with a local ACE-Step server and render them as a finished video.

Every cue follows its own plan (scripts/ai_plan.py): instruments, key, tempo, time signature
and a section outline. Cues are checked for duplicates, beat and variety, arranged into one
continuous mix, mastered to YouTube's loudness reference, and packaged with thumbnails, a
Short, chapters and upload copy.
"""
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

from soundtrack.audio import fit_loudness, loudest_window, prepare, write_mix
from soundtrack.common import FFMPEG, RATE
from soundtrack.metadata import chapters as album_chapters, write_ffmetadata
from soundtrack.video import AUDIO_BITRATE, STEREO, render_short, render_video
from soundtrack.visuals import short_overlay

from scripts.ai_arrangement import order_passages, rhythmic_overlap
from scripts.ai_copy import length_words, write_copy
from scripts.ai_plan import CALM, PACE, as_record, plan_cues, preview_plan
from scripts.ai_presets import PURPOSES
from scripts.ai_quality import (LOUDNESS, TARGET_LUFS, audit_mix, check_cue, encoded_overshoot, protect_peaks,
                                pulse_score, same_cue, signature)

# minutes -> (cues, seconds per cue, video seconds). 0 is the short preview. Cues are made
# about 10% longer than their share: ACE-Step ends cues with quiet fades and gaps that the
# mix trims, and crossfades overlap the joins. Real 110-second cues gave about 103 seconds.
LENGTHS = {0: (1, 33, 30), 5: (3, 125, 300), 60: (16, 255, 3600), 70: (19, 250, 4200)}
SERVER = os.environ.get("ACESTEP_SERVER", "http://127.0.0.1:8001")
SHORT_SECONDS = 45


class ACEStep:
    def __init__(self, thinking=None):
        self.opener = build_opener(ProxyHandler({}))
        token = os.environ.get("ACESTEP_API_KEY")
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}
        # The planning language model is only loaded on GPU runners.
        self.thinking = os.environ.get("ACESTEP_THINKING") == "true" if thinking is None else thinking

    def post(self, path, body):
        request = Request(SERVER + path, json.dumps(body).encode(),
                          {**self.headers, "Content-Type": "application/json"})
        with self.opener.open(request, timeout=30) as response:
            result = json.load(response)
        if result.get("code") != 200:
            raise RuntimeError(f"ACE-Step rejected {path} (code {result.get('code')})")
        return result["data"]

    def request(self, plan, duration, seed):
        body = {
            "prompt": plan.caption, "lyrics": plan.lyrics, "task_type": "text2music",
            "audio_duration": duration, "batch_size": 1, "audio_format": "wav",
            "use_random_seed": False, "seed": seed, "bpm": plan.bpm, "key_scale": plan.key,
            "time_signature": plan.meter,
        }
        if self.thinking:
            body["thinking"] = True
        return body

    def generate(self, plan, duration, destination, seed, timeout=900):
        task = self.post("/release_task", self.request(plan, duration, seed))["task_id"]
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            rows = self.post("/query_result", {"task_id_list": [task]})
            if rows and rows[0]["status"] == 2:
                raise RuntimeError(f"ACE-Step generation failed for {destination.stem}")
            if rows and rows[0]["status"] == 1:
                path = json.loads(rows[0]["result"])[0]["file"]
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


def _time_for(deadline, took):
    """Whether another generation of the same length still fits before the deadline."""
    return deadline is None or took is None or time.monotonic() + took * 1.25 + 60 < deadline


def generate_unique(client, plan, duration, cue, known, purpose, *, rhythmic=False, deadline=None,
                    timeout=900):
    """Generate one fresh cue for `plan`, keeping the best of at most two good candidates.

    Retries once after a failed generation, replaces duplicates of published cues, and makes
    one alternate when the beat misses the requested tempo or the cue sounds like a loop,
    if time allows. Returns the cue's record.
    """
    used_seeds = {record["seed"] for record in known}
    best, took, failures, candidates = None, None, 0, 0
    for attempt in range(5):
        if best and not _time_for(deadline, took):
            print("No time left for an alternate; keeping the best cue so far.", flush=True)
            break
        seed = secrets.randbelow(2**31 - 1)
        while seed in used_seeds:
            seed = secrets.randbelow(2**31 - 1)
        used_seeds.add(seed)
        candidate = cue.with_name(f"{cue.stem}-try{attempt}.wav")
        began = time.monotonic()
        try:
            client.generate(plan, duration, candidate, seed, timeout=timeout)
            waves, varied = check_cue(candidate, purpose)
        except (OSError, RuntimeError) as error:
            candidate.unlink(missing_ok=True)
            failures += 1
            print(f"Generation failed ({error}).", flush=True)
            if failures >= 2 or not _time_for(deadline, time.monotonic() - began):
                if best:
                    break
                raise
            print("Retrying once with a new seed.", flush=True)
            continue
        took = time.monotonic() - began
        record = {"sha256": fingerprint(candidate), "seed": seed, "signature": signature(candidate),
                  "pulse": waves, "variety": varied, "plan": as_record(plan)}
        if any(same_cue(record, previous) for previous in known):
            print("Duplicate or near-identical cue detected, generating a replacement.", flush=True)
            candidate.unlink()
            continue
        pulse = pulse_score(waves, plan.bpm, purpose) if rhythmic else 1.0
        score = pulse + (0.0 if varied["loopy"] else 1.0) + 0.3 * (varied["harmonic_change"] or 0)
        if best is None or score > best[0]:
            if best:
                best[2].unlink(missing_ok=True)
            best = (score, record, candidate)
        else:
            candidate.unlink()
        candidates += 1
        if (pulse >= 0.7 and not varied["loopy"]) or candidates >= 2:
            break
        reason = "sounds loop-like" if varied["loopy"] else "has a weak beat at the requested tempo"
        print(f"The cue {reason}; trying one alternate if time allows.", flush=True)
    if best is None:
        raise RuntimeError("ACE-Step repeatedly returned a previously generated cue")
    best[2].replace(cue)
    known.append(best[1])
    return best[1]


def reencode_audio(video, mix, audio_filter, seconds, fade):
    """Replace the video's audio with the mix through `audio_filter`, keeping picture and chapters."""
    temporary = video.with_name("audio-corrected.mp4")
    subprocess.run(FFMPEG + [
        "-i", str(video), "-f", "f32le", "-ar", str(RATE), "-ac", "2", "-i", str(mix),
        "-map", "0:v:0", "-map", "1:a:0", "-map_chapters", "0", "-c:v", "copy",
        "-af", f"{audio_filter},{STEREO},afade=t=out:st={max(0, seconds - fade)}:d={fade}",
        "-t", str(seconds), "-c:a", "aac", "-b:a", AUDIO_BITRATE, "-movflags", "+faststart", str(temporary),
    ], check=True)
    temporary.replace(video)


def read_batches(directory, known, count, brief=None):
    cues, accepted = [], []
    for index in range(count):
        batch = directory / f"ai-cue-{index}"
        cue = batch / "cue.wav"
        record = json.loads((batch / "cue.json").read_text(encoding="utf-8"))
        if fingerprint(cue) != record["sha256"]:
            raise RuntimeError(f"Cue {index + 1} failed fingerprint verification")
        if brief is not None and record.get("brief") != brief:
            raise RuntimeError(f"Cue {index + 1} was generated for a different brief or has no recovery metadata")
        if any(same_cue(record, previous) for previous in known):
            raise RuntimeError(f"Cue {index + 1} duplicates a current or previously published cue")
        known.append(record)
        cues.append(cue)
        accepted.append(record)
    return cues, accepted


def _plan_of(record, index):
    """The cue's plan, or a plain label for cues made before plans were recorded."""
    plan = record.get("plan") or {}
    return {"chapter": plan.get("chapter") or f"Cue {index + 1:02}", "key": plan.get("key", ""),
            "bpm": plan.get("bpm"), "lead": plan.get("lead", ""), "meter": plan.get("meter", ""),
            "caption": plan.get("caption", ""), "lyrics": plan.get("lyrics", ""),
            "variety": record.get("variety")}


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--title", required=True)
    parser.add_argument("--mood", default="")
    parser.add_argument("--purpose", choices=PURPOSES, default="General listening")
    parser.add_argument("--visual-mode", choices=("footage", "stills", "text"), default="stills")
    parser.add_argument("--profile", choices=("general", "ethiopian", "house"), default="general")
    parser.add_argument("--thumbnail-movie", default="", help="Optional movie for house-mix thumbnails")
    parser.add_argument("--image-query", default="", help="Real photo search for still-image mode")
    parser.add_argument("--minutes", type=int, choices=(5, 60, 70))
    parser.add_argument("--preview", "--cpu-preview", dest="preview", action="store_true",
                        help="Generate one 30-second cue to judge the sound")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--cue-index", type=int, choices=range(max(c for c, _, _ in LENGTHS.values())),
                      help="Generate one hosted batch")
    mode.add_argument("--assemble", type=Path, help="Assemble all hosted batch artifacts")
    parser.add_argument("--remaster", action="store_true", help="Re-render one exact, registered cue batch")
    parser.add_argument("--clips", nargs="+", type=Path, help="Local video clips for the film reel")
    parser.add_argument("--history", type=Path, required=True, help="Published cue registry directory")
    parser.add_argument("--record", type=Path, help="Where to write this video's cue record "
                        "(default: a new file in --history)")
    parser.add_argument("--plan-seed", default="", help="Shared by every job of one playlist")
    parser.add_argument("--deadline-minutes", type=float, help="Stop making alternates after this long")
    parser.add_argument("--no-extra-photos", action="store_true", help="Use only the bundled Ethiopian photos")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    args.title = " ".join(args.title.split())
    args.mood = " ".join(args.mood.split())
    args.image_query = " ".join(args.image_query.split())
    if not args.title or len(args.title) > 100 or len(args.mood) > 300 or len(args.image_query) > 180:
        parser.error("Use a title of 1–100 characters, a mood of up to 300 characters, "
                     "and an image query of up to 180 characters.")
    if args.profile == "ethiopian":
        args.visual_mode = "stills"
    if args.profile == "house":
        args.visual_mode = "text"
    if args.minutes is None:
        args.minutes = 60 if args.assemble or args.cue_index is not None else 5
    if args.preview and (args.cue_index is not None or args.assemble):
        parser.error("The preview is a single job.")
    if args.remaster and not args.assemble:
        parser.error("Remastering requires a complete previously registered batch.")
    count = LENGTHS[0 if args.preview else args.minutes][0]
    if args.cue_index is not None and args.cue_index >= count:
        parser.error(f"Cue index must be below {count} for this duration.")
    if not args.history.is_dir():
        parser.error("The cue history directory must already exist.")
    return args


def main(argv=None):
    args = parse_args(argv)
    title, purpose, profile = args.title, args.purpose, args.profile
    count, cue_length, seconds = LENGTHS[0 if args.preview else args.minutes]
    deadline = time.monotonic() + args.deadline_minutes * 60 if args.deadline_minutes else None
    seed = int.from_bytes(hashlib.sha256(title.encode()).digest()[:8], "big")
    plan_seed = int.from_bytes(hashlib.sha256(
        f"{args.plan_seed or secrets.token_hex(8)}|{title}|{args.mood}|{purpose}|{profile}".encode()).digest()[:8], "big")
    history = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(args.history.glob("*.json"))]
    known = [cue for record in history for cue in record["cues"]]
    brief = {"title": title, "input_mood": args.mood, "purpose": purpose, "profile": profile,
             "minutes": args.minutes}
    rhythmic = purpose in PACE or (profile == "house" and purpose not in CALM)
    plans = ([preview_plan(purpose, profile, args.mood, plan_seed)] if args.preview
             else plan_cues(count, purpose, profile, args.mood, plan_seed))
    args.out.mkdir(parents=True, exist_ok=True)

    if args.cue_index is not None:
        plan = plans[args.cue_index]
        print(f"Cue {args.cue_index + 1}/{count}: {plan.chapter}, {plan.key}, {plan.bpm} BPM.\n{plan.caption}\n{plan.lyrics}",
              flush=True)
        record = generate_unique(ACEStep(), plan, cue_length, args.out / "cue.wav", known, purpose,
                                 rhythmic=rhythmic, deadline=deadline, timeout=7800)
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
            cues, accepted, client = [], [], ACEStep()
            for index, plan in enumerate(plans):
                print(f"Generating cue {index + 1}/{count}: {plan.chapter}, {plan.key}, {plan.bpm} BPM.", flush=True)
                cue = scratch / f"Cue {index + 1:02}.wav"
                accepted.append(generate_unique(client, plan, cue_length, cue, known, purpose,
                                                rhythmic=rhythmic, deadline=deadline))
                cues.append(cue)
        cue_plans = [_plan_of(record, index) for index, record in enumerate(accepted)]

        sources, passages, credits = prepare(cues, [(cue.stem, "") for cue in cues], scratch)
        if len(credits) != count:
            raise RuntimeError(f"ACE-Step returned {len(credits)} usable cues out of {count}")
        mix = scratch / "mix.pcm"
        timeline = [(0.0, 0)]
        if args.preview:
            # Keep the model's arrangement intact so the preview tests its musical structure.
            frames = seconds * RATE
            if len(sources[0]) < frames:
                raise RuntimeError("ACE-Step returned less than 30 seconds of audio")
            sources[0][:frames].tofile(mix)
        else:
            ordered, available = order_passages(sources, passages, purpose, rhythmic, planned=range(count))
            if available < seconds * RATE:
                raise RuntimeError(f"The cues give {available / RATE:.0f}s of usable audio after trimming quiet "
                                   f"gaps and crossfades, short of {seconds}s; the mix never repeats audio")
            timeline = write_mix(mix, sources, ordered, seconds, random.Random(accepted[0]["seed"]),
                                 style="album", cue_overlap=rhythmic_overlap if rhythmic else None)
        labels = [plan["chapter"] for plan in cue_plans]
        chapter_list = [] if args.preview else album_chapters("album", timeline, labels, seconds)
        metadata = write_ffmetadata(scratch / "chapters.txt", title, chapter_list, seconds) if chapter_list else None

        visual_seconds, credits_out = None, []
        if args.visual_mode == "text":
            from scripts.ai_text import text_presentation
            reel, text, credits_out, _ = text_presentation(title, purpose, args.out, scratch, seconds, seed,
                                                           args.thumbnail_movie)
            backdrop = None
        elif args.visual_mode == "stills":
            from scripts.ai_stills import still_presentation
            reel, text, credits_out = still_presentation(
                title, seed, seconds, chapter_list, args.out, scratch, ethiopian=profile == "ethiopian",
                image_query=args.image_query, purpose=purpose, extra_photos=not args.no_extra_photos,
                mood=args.mood)
            backdrop = None
        else:
            from scripts.ai_visuals import film_presentation
            reel, backdrop, text, credits_out, visual_seconds = film_presentation(
                title, seed, seconds, chapter_list, args.out, scratch, clips=args.clips)

        target = LOUDNESS.get(purpose, TARGET_LUFS)
        audio_filter, headroom = fit_loudness(mix, target=target), 1.0
        video, fade = args.out / "original-music.mp4", 0.8 if args.preview else 5
        render_video(mix, reel, backdrop, text, video, seconds, draft=False, audio_filter=audio_filter,
                     metadata=metadata, audio_fade_seconds=fade, still_frames=args.visual_mode != "footage")
        # AAC can push a few peaks above the limit. Lower only the limiter's ceiling by that much
        # and re-encode the audio, instead of turning the whole mix down.
        for _ in range(2):
            overshoot = encoded_overshoot(video)
            if not overshoot:
                break
            headroom += overshoot + 0.3
            print(f"Encoding raised peaks {overshoot:.1f} dB over the limit; lowering the limiter ceiling.", flush=True)
            audio_filter = fit_loudness(mix, target=target, headroom=headroom)
            reencode_audio(video, mix, audio_filter, seconds, fade)
        protect_peaks(video)  # Last resort; rarely needed after the ceiling is lowered.

        short = None
        if not args.preview and seconds >= SHORT_SECONDS + 15:
            start = loudest_window(mix, seconds, SHORT_SECONDS)
            overlay = short_overlay(title, f"Full {length_words(seconds).lower()} mix on the channel",
                                    scratch / "short-overlay.png")
            # The finished video is the picture source, so the Short shows its words and motion too.
            render_short(mix, video, None, overlay, args.out / "short.mp4", start, SHORT_SECONDS, audio_filter)
            short = {"file": "short.mp4", "source_start": start, "seconds": SHORT_SECONDS}

    audit_mix(video, timeline, purpose, profile == "house", target, args.out / "audio-quality.json",
              visual_seconds=visual_seconds, cues=cue_plans)

    if not args.remaster:
        record = args.record or args.history / f"{accepted[0]['seed']}.json"
        record.parent.mkdir(parents=True, exist_ok=True)
        with record.open("x", encoding="utf-8") as file:
            json.dump({"run_id": os.environ.get("GITHUB_RUN_ID"), "cues": accepted}, file, indent=2)
            file.write("\n")

    thumbnails = sorted((path.name for path in args.out.glob("thumbnail*.jpg")),
                        key=lambda name: (name != "thumbnail.jpg", len(name), name))
    write_copy(args.out, title=title, profile=profile, purpose=purpose, seconds=seconds, plans=cue_plans,
               chapter_list=chapter_list, visual_credits=credits_out, imagery=args.visual_mode, mood=args.mood,
               seed=seed, short=short, thumbnails=thumbnails, extra={"audio_quality": "audio-quality.json"})
    print(f"Finished. Outputs are in {args.out}/.", flush=True)


if __name__ == "__main__":
    main()
