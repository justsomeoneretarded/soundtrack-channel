"""Use the soundtrack renderer's film imagery with an original AI score."""
from PIL import Image

from soundtrack.footage import analyse, gather, still, work_details
from soundtrack.reel import build_reel, frame_size, plan_reel
from soundtrack.thumbnails import (
    candidate_frames, fallback_frames, make_thumbnails, named_people, short_character, tmdb_frames,
)
from soundtrack.tmdb import lookup
from soundtrack.visuals import plain_backdrop, text_timeline


def film_presentation(title, seed, seconds, chapters, output, scratch, clips=None):
    if clips is None:
        characters, others, _ = work_details(title)
        info = lookup(title)
        if info and info["cast"]:
            billed = [short_character(person["character"]) for person in info["cast"]]
            characters = list(dict.fromkeys(billed[:4] + characters))[:4]
        clips, credits = gather(title, scratch / "visual-uploads", characters, others,
                                max_videos=14 if seconds >= 3600 else 10)
    else:
        characters, info = [], None
        credits = [(path.stem, "") for path in clips]

    analysis = analyse(clips, credits, scratch / "analysis")
    shots = plan_reel(analysis, seed)
    reel, unique_seconds = build_reel(shots, scratch / "reel", seconds, seed)
    if not reel:
        raise RuntimeError("No usable movie footage was found for the film reel. Check the video-source logs.")
    backdrop = plain_backdrop(scratch / "backdrop.png")
    frames, lead, lead_person = [], "", None
    if info and info["backdrops"]:
        frames, lead_seen = tmdb_frames(info, scratch / "tmdb")
        if lead_seen and info["cast"]:
            lead, lead_person = short_character(info["cast"][0]["character"]), 0
    if not frames and analysis.faces:
        named = named_people(analysis, characters) if analysis.recognised else {}
        lead = next((name for name in characters if name in named), "")
        lead_person = named.get(lead)
        frames = candidate_frames(analysis, still, lead=lead_person)
    if len(frames) < 6:
        frames += fallback_frames(shots, still, 6 - len(frames))
    if not frames:
        frames = [(Image.open(backdrop).convert("RGB"), None, -1)]
    make_thumbnails(frames, title, lead, output, seed, lead_person=lead_person, lead_style="dedication")
    width, height, _ = frame_size(False)
    text = text_timeline(title, "", chapters, seconds, scratch / "text", (width, height))
    return reel, backdrop, text, [video.credit for video in analysis.videos], unique_seconds
