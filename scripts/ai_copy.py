"""YouTube copy for the AI mixes: title options, a readable description, tags, and a manifest."""
import json
import re

from soundtrack.common import terms, timestamp
from soundtrack.metadata import hashtag

FOR = {
    "General listening": "Listening", "Study": "Studying", "Work / Focus": "Deep Focus",
    "Walking": "Walking", "Sleeping": "Sleep", "Running": "Running", "Workout": "Workouts",
    "Relaxation": "Relaxing", "Meditation": "Meditation", "Reading": "Reading", "Gaming": "Gaming",
}
USE = {
    "General listening": "for listening anywhere",
    "Study": "for studying: calm, steady and easy to keep in the background",
    "Work / Focus": "for deep work: steady and even, with nothing that jumps out",
    "Walking": "for walking, with an easy, steady stride",
    "Sleeping": "for falling asleep: soft, slow and without drums",
    "Running": "for running, with a steady driving beat",
    "Workout": "for training, with punchy drums and high energy",
    "Relaxation": "for unwinding, with warm, slow-moving harmony",
    "Meditation": "for meditation: spacious, quiet and still",
    "Reading": "for reading, soft enough to stay out of the way",
    "Gaming": "for gaming, with a clear pulse and evolving patterns",
}
NOUN = {
    "General listening": "", "Study": "Study", "Work / Focus": "Focus", "Walking": "Walking",
    "Sleeping": "Sleep", "Running": "Running", "Workout": "Workout", "Relaxation": "Relaxing",
    "Meditation": "Meditation", "Reading": "Reading", "Gaming": "Gaming",
}
TO = {
    "Study": "Study", "Work / Focus": "Focus", "Reading": "Read", "Relaxation": "Relax",
    "Sleeping": "Sleep", "Meditation": "Meditate", "Gaming": "Game", "Walking": "Walk",
    "Running": "Run", "Workout": "Train", "General listening": "Dream",
}
GENRE = {"general": "Cinematic Music", "ethiopian": "Ethio-Jazz", "house": "House Music"}
HASHTAGS = {"general": ["#CinematicMusic", "#InstrumentalMusic", "#AIMusic"],
            "ethiopian": ["#EthioJazz", "#Tizita", "#EthiopianMusic", "#AIMusic"],
            "house": ["#HouseMusic", "#DeepHouse", "#InstrumentalHouse", "#AIMusic"]}


def length_words(seconds):
    if seconds % 3600 == 0:
        hours = seconds // 3600
        return "1 Hour" if hours == 1 else f"{hours} Hours"
    if seconds >= 60:
        return f"{round(seconds / 60)} Minutes"
    return f"{seconds} Seconds"


def _fit(text, limit=100):
    if len(text) <= limit:
        return text
    return text[:limit - 1].rsplit(" ", 1)[0].rstrip(" |—-,") + "…"


def _instruments(plans, count=2):
    seen = []
    for plan in plans:
        name = re.sub(r"\b(chords|stabs|alone|in unison)\b", "", plan["lead"]).strip()
        if name and name not in seen:
            seen.append(name)
    return seen[:count]


def title_options(title, profile, purpose, seconds, plans, seed=0):
    """Five titles under 100 characters, in different shapes so they can be A/B tested."""
    length, genre = length_words(seconds), GENRE[profile]
    use = "" if purpose == "General listening" else FOR.get(purpose, "")
    pair = " & ".join(word.title() for word in _instruments(plans))
    verb = ("Focus" if purpose in {"Study", "Work / Focus"} else
            "Unwind" if purpose in {"Relaxation", "Reading", "Sleeping", "Meditation"} else "Move")
    if terms(use) <= terms(title):
        # The title already says what the music is for; don't say it twice.
        options = [f"{title} | {length} of Original {genre}", f"{length} {genre} | {title}",
                   f"{title} — {pair} ({length})" if pair else f"{title} — Original {genre} ({length})",
                   f"{title} | {genre} Mix | {length}", f"{title} | {genre} to {verb} To | {length}"]
    else:
        options = [
            f"{title} | {length} of Original {genre} for {use}",
            " ".join(f"{length} {genre.removesuffix(' Music')} {NOUN.get(purpose, '')} Music | {title}".split()),
            f"{title} — {pair} for {use} ({length})" if pair else f"{title} — {genre} for {use} ({length})",
            f"{NOUN[purpose]} Music: {title} | {length} {genre}" if NOUN.get(purpose)
            else f"{title} | Original {genre} | {length}",
            f"{title} | {genre} Mix to {verb} | {length}",
        ]
    # Every channel leads with the house style: "Late Night Build — Deep House Mix to Focus
    # (1 Hour)", "City After Midnight — Cinematic Music to Study (1 Hour)".
    lead = {"house": "Deep House Mix", "general": "Cinematic Music", "ethiopian": "Ethio-Jazz"}[profile]
    action = verb if profile == "house" else TO.get(purpose, verb)
    options.insert(0, f"{title} — {lead} to {action} ({length})")
    return list(dict.fromkeys(_fit(option) for option in options))[:5]


def description(title, profile, purpose, seconds, plans, chapter_list, visual_credits, imagery, mood=""):
    leads = _instruments(plans, 4)
    sound = ", ".join(leads[:-1]) + f" and {leads[-1]}" if len(leads) > 1 else (leads[0] if leads else "")
    keys = sorted({plan["key"] for plan in plans})
    bpms = [plan["bpm"] for plan in plans if plan.get("bpm")]
    lines = [f"{length_words(seconds)} of original {GENRE[profile].lower()} {USE.get(purpose, '')}."]
    if sound:
        shape = ("It moves from a quiet opening to a fuller middle and settles again at the end."
                 if len(plans) > 2 else "")
        lines[0] += f" The lead passes between {sound}. {shape}".rstrip()
    if mood:
        lines.append(f"Mood: {mood}.")
    if chapter_list:
        lines.append("Chapters\n" + "\n".join(f"{timestamp(start)} {label}" for start, label in chapter_list))
    details = [f"Keys: {', '.join(keys)}." if keys else "",
               f"Tempo: {min(bpms)}–{max(bpms)} BPM." if bpms and min(bpms) != max(bpms)
               else f"Tempo: {bpms[0]} BPM." if bpms else ""]
    lines.append("About the music\nEvery cue was generated for this video with ACE-Step, an open-source "
                 "AI music model, from a written plan for its instruments, key, tempo and sections, then "
                 f"arranged into one continuous mix. No cue repeats across the channel. {' '.join(d for d in details if d)}"
                 .rstrip())
    if visual_credits:
        heading = {"text": "Thumbnail source", "stills": "Photos", "footage": "Visual sources"}.get(imagery, "Visuals")
        lines.append(heading + "\n" + "\n".join(f"{name} — {url}" if url else name for name, url in visual_credits))
    tags = [tag for tag in (hashtag(title),) if tag] + HASHTAGS[profile]
    lines.append(" ".join(dict.fromkeys(tags)))
    return "\n\n".join(lines) + "\n"


def tags(title, profile, purpose, seconds, plans):
    use, genre = FOR.get(purpose, "listening").lower(), GENRE[profile].lower()
    values = [title, f"{title} music", f"{genre} for {use}", f"{use} music", f"{length_words(seconds).lower()} {genre}",
              f"{genre} mix", "instrumental music", "ai music", "original music"]
    values += {"general": ["cinematic music", "ambient music", "focus music"],
               "ethiopian": ["ethio jazz", "tizita", "ethiopian music", "ethiopian jazz", "addis ababa"],
               "house": ["deep house", "house music mix", "focus house", "work music"]}[profile]
    values += [plan["lead"] for plan in plans]
    result, seen, total = [], set(), 0
    for value in values:
        value = re.sub(r"[<>,]", "", value).strip()
        if not value or value.casefold() in seen or total + len(value) + 1 > 480:
            continue
        seen.add(value.casefold())
        result.append(value)
        total += len(value) + 1
    return result


def write_copy(out, *, title, profile, purpose, seconds, plans, chapter_list, visual_credits, imagery,
               mood="", seed=0, short=None, thumbnails=(), extra=None):
    options = title_options(title, profile, purpose, seconds, plans, seed)
    (out / "youtube-title.txt").write_text(options[0] + "\n", encoding="utf-8")
    (out / "youtube-title-options.txt").write_text(
        "\n".join(f"{index}. {option}" for index, option in enumerate(options, 1)) + "\n", encoding="utf-8")
    (out / "youtube-description.txt").write_text(
        description(title, profile, purpose, seconds, plans, chapter_list, visual_credits, imagery, mood),
        encoding="utf-8")
    keywords = tags(title, profile, purpose, seconds, plans)
    (out / "youtube-tags.txt").write_text(", ".join(keywords) + "\n", encoding="utf-8")
    manifest = {
        "title": title, "profile": profile, "purpose": purpose, "seconds": seconds,
        "youtube_title": options[0], "title_options": options, "tags": keywords,
        "chapters": [{"start": start, "timestamp": timestamp(start), "title": label} for start, label in chapter_list],
        "cues": plans, "visual_sources": [{"name": name, "url": url or None} for name, url in visual_credits],
        "thumbnails": list(thumbnails), "short": short, **(extra or {}),
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return options
