"""A plan for every cue: what to play, in which key and tempo, and how it unfolds.

ACE-Step reads two texts. The caption describes the overall sound (style, instruments, mood,
energy) in plain words, and the lyrics field is the "temporal script": section tags such as
[Intro - piano] or [Bridge - strings enter] that shape how the cue unfolds. Instrumental
music sends only tags. Each cue also gets its own key, tempo and time signature, so an hour
moves through related keys and changing lead instruments instead of repeating one prompt.

The listening purpose sets a complexity budget: sleep music changes slowly and gently,
workout music keeps its pulse, general listening gets a full arc with a climax. Every
purpose still varies across the hour.
"""
from dataclasses import asdict, dataclass
import random

import numpy as np

# Energy arc across a playlist (0 = quiet, 1 = full): quiet start, build, a reflective dip,
# a peak, then a gentle close. Purposes scale it into their own range.
ARC = [0.15, 0.45, 0.65, 0.4, 0.7, 0.95, 0.3]

CALM = {"Sleeping", "Meditation"}
GENTLE = {"Reading", "Relaxation"}
FOCUS = {"Study", "Work / Focus"}
PACE = {"Walking": (95, 115), "Running": (155, 175), "Workout": (125, 145)}

# Energy range each purpose allows, and how many sections a cue may have.
BUDGET = {
    "Sleeping": (0.0, 0.25, 3), "Meditation": (0.0, 0.3, 3),
    "Reading": (0.1, 0.4, 3), "Relaxation": (0.1, 0.45, 4),
    "Study": (0.15, 0.5, 4), "Work / Focus": (0.25, 0.6, 4),
    "Walking": (0.4, 0.7, 4), "Running": (0.65, 0.95, 4), "Workout": (0.6, 1.0, 5),
    "Gaming": (0.3, 0.95, 5), "General listening": (0.1, 1.0, 5),
}

PURPOSE_WORDS = {
    "General listening": "clear melodies with room for contrast",
    "Study": "calm background music, steady and unobtrusive, a gentle repeating melody",
    "Work / Focus": "steady forward motion, even dynamics, no sudden loud entrances",
    "Walking": "relaxed walking groove, light percussion",
    "Sleeping": "very soft and slow, no drums, long sustained notes",
    "Running": "driving steady beat, strong accents, no beatless breaks",
    "Workout": "punchy drums and bass, high steady energy",
    "Relaxation": "warm and soft, slow chord changes",
    "Meditation": "spacious and still, quiet sustained textures",
    "Reading": "soft accompaniment, no loud solos, even volume",
    "Gaming": "clear pulse, evolving patterns, controlled peaks",
}


@dataclass
class Profile:
    name: str
    palette: str              # The genre and sound that stay constant across the hour.
    leads: tuple              # Lead instruments, rotated cue by cue.
    support: str              # Accompaniment for active music.
    calm_support: str         # Accompaniment for sleep, meditation and reading.
    keys: tuple               # Home keys to start from.
    chapter_phases: tuple     # Names for the chapters, quiet to full.


GENERAL = Profile(
    "general", "cinematic instrumental",
    ("felt piano", "solo cello", "warm analog synth pads", "nylon-string guitar", "French horn",
     "celesta and harp", "solo violin", "Rhodes electric piano", "alto flute", "string quartet"),
    "soft strings, warm bass, restrained percussion", "soft string pads, no drums",
    ("A minor", "D minor", "E minor", "C major", "G major", "F major"),
    ("Opening", "First Light", "Drift", "Rising", "Reverie", "Gathering", "Summit", "Afterglow"),
)
# The four Ethiopian qenet (modes). The model may not know the names, so each is also
# described in words.
QENET = (
    ("Tizita", "nostalgic minor pentatonic melody"),
    ("Bati", "bluesy pentatonic melody"),
    ("Ambassel", "dark, haunting pentatonic melody"),
    ("Anchihoye", "mysterious pentatonic melody with unusual intervals"),
)
ETHIOPIAN = Profile(
    "ethiopian", "Ethio-jazz instrumental, Ethiopian groove",
    ("vibraphone", "tenor saxophone", "Hammond organ", "krar lyre", "masenqo fiddle",
     "washint bamboo flute", "trumpet and saxophone in unison", "Rhodes electric piano"),
    "melodic electric bass, kebero hand drums, light drum kit", "soft melodic bass, gentle hand percussion",
    ("C minor", "D minor", "E minor", "A minor", "G minor"),
    ("Coffee", "Evening", "Market", "Highlands", "Night", "Lalibela", "Homecoming"),
)
HOUSE = Profile(
    "house", "instrumental deep house, four-on-the-floor kick",
    ("warm piano chords", "organ stabs", "analog synth chords", "plucked synth arpeggio",
     "filtered disco strings", "Rhodes chords", "smooth saw pad"),
    "rolling bassline, crisp offbeat hi-hats, claps", "soft kick, deep bass, airy pads",
    ("A minor", "F minor", "C minor", "G minor", "D minor"),
    ("Warm-Up", "Groove", "Deeper", "Lift", "Peak Time", "After Hours", "Cool-Down"),
)
PROFILES = {"general": GENERAL, "ethiopian": ETHIOPIAN, "house": HOUSE}

# Circle of fifths. A major key and its relative minor share a position.
MAJORS = ("C", "G", "D", "A", "E", "B", "F#", "Db", "Ab", "Eb", "Bb", "F")
MINORS = ("A", "E", "B", "F#", "C#", "G#", "Eb", "Bb", "F", "C", "G", "D")


@dataclass
class CuePlan:
    index: int
    caption: str
    lyrics: str
    bpm: int
    key: str
    meter: str
    lead: str
    energy: float
    chapter: str


def _position(key):
    note, mode = key.split()
    names = MAJORS if mode == "major" else MINORS
    return names.index(note), mode


def _name(position, mode):
    return f"{(MAJORS if mode == 'major' else MINORS)[position % 12]} {mode}"


def key_path(home, count, rng, purpose):
    """Related keys: neighbours on the circle of fifths or the relative major/minor.

    Calm purposes mostly stay near home. The last cue returns home so the hour resolves.
    """
    position, mode = _position(home)
    keys = [home]
    stay = 0.55 if purpose in CALM | GENTLE else 0.25
    for index in range(1, count):
        if index == count - 1 and count > 2:
            keys.append(home)
            break
        roll = rng.random()
        if roll < stay:
            pass
        elif roll < stay + (1 - stay) / 2:
            mode = "minor" if mode == "major" else "major"
        else:
            # Don't wander more than two steps from home.
            home_position = _position(home)[0]
            step = rng.choice((-1, 1))
            if abs((position + step - home_position + 6) % 12 - 6) > 2:
                step = -step
            position = (position + step) % 12
        keys.append(_name(position, mode))
    return keys


def energy_curve(count, purpose):
    low, high, _ = BUDGET.get(purpose, BUDGET["General listening"])
    if purpose in PACE:
        shape = [0.55, 0.8, 0.9, 0.75, 1.0, 0.85, 0.6]  # Keep moving; no deep valleys.
    elif purpose in CALM:
        shape = [0.6, 0.5, 0.4, 0.3, 0.2]  # Settle steadily.
    else:
        shape = ARC
    points = np.interp(np.linspace(0, 1, count), np.linspace(0, 1, len(shape)), shape)
    return [round(float(low + (high - low) * point), 3) for point in points]


def tempo(purpose, profile, energy, meter):
    if purpose in PACE:
        low, high = PACE[purpose]
    elif profile.name == "house":
        low, high = (100, 112) if purpose in CALM | GENTLE else (118, 126)
    elif purpose in CALM:
        low, high = 56, 66
    elif profile.name == "ethiopian" and meter == "6":
        low, high = 70, 96  # Counted in dotted quarters; the lilt reads faster.
    else:
        low, high = 64, 112
    return int(round(low + (high - low) * energy))


def energy_words(energy):
    if energy < 0.25:
        return "gentle and sparse"
    if energy < 0.5:
        return "warm and flowing"
    if energy < 0.75:
        return "fuller arrangement, building momentum"
    return "full ensemble, soaring and powerful"


def sections(profile, purpose, lead, partner, energy, index, count):
    """Section tags for the lyrics field, matching the caption's instruments."""
    _, _, most = BUDGET.get(purpose, BUDGET["General listening"])
    first, last = index == 0, index == count - 1
    if profile.name == "house":
        if purpose in CALM | GENTLE:
            tags = [f"Intro - soft kick, {partner}", f"Groove - adding {lead}", "Breakdown - pads only",
                    f"Outro - {lead}, fading"]
        elif purpose in PACE:
            tags = ["Intro - kick and hats", f"Groove - bassline and {lead}", f"Variation - adding {partner}",
                    "Build - keep the kick", f"Drop - full groove with {lead}", "Outro - drums and bass"]
        else:
            tags = ["Intro - kick and hats", "Groove - bassline enters", f"Theme - {lead}",
                    "Breakdown - chords only, no kick", "Build", f"Drop - full groove with {lead}",
                    "Outro - drums only"]
    elif purpose in CALM:
        tags = [f"Intro - {lead} alone, very soft", f"Theme - adding {partner}, softly",
                f"Outro - {lead}, fade out"]
    elif purpose in PACE:
        tags = ["Intro - drums and bass", f"Theme - {lead}", f"Variation - answer on {partner}",
                "Groove - steady beat continues", f"Theme - {lead} returns", "Outro - steady beat to the end"]
    else:
        middle = (f"Bridge - melody on {partner}" if energy < 0.6
                  else f"Climax - full ensemble, {lead} soars")
        tags = [f"Intro - {lead} alone", f"Theme - adding {partner}", f"Variation - melody passes to {partner}",
                middle, f"Theme - {lead} returns", f"Outro - {lead}, fade out"]
    if first and tags[0].startswith("Intro"):
        tags[0] += ", slow build"
    if last:
        tags[-1] = tags[-1].replace("fade out", "resolve and fade out") if "fade" in tags[-1] \
            else tags[-1] + ", resolve"
    # Keep intro and outro; trim the middle to the purpose's section budget.
    if len(tags) > most:
        middle = tags[1:-1]
        # The first theme always stays; the other middle sections rotate from cue to cue.
        keep = [0] + sorted(random.Random(index).sample(range(1, len(middle)), most - 3))
        tags = [tags[0], *(middle[i] for i in keep), tags[-1]]
    return "\n\n".join(f"[{tag}]" for tag in tags)


def plan_cues(count, purpose, profile_name="general", mood="", seed=0):
    """Plans for `count` cues, in generation order (the playlist is reordered later)."""
    profile = PROFILES[profile_name]
    rng = random.Random(seed)
    leads = list(profile.leads)
    rng.shuffle(leads)
    keys = key_path(rng.choice(profile.keys), count, rng, purpose)
    energies = energy_curve(count, purpose)
    support = profile.calm_support if purpose in CALM | GENTLE else profile.support
    if profile.name == "general" and purpose in CALM:
        support = "soft string pads, no drums"
    plans = []
    for index in range(count):
        # The partner shifts each time the leads come round again, so no pairing repeats.
        lead = leads[index % len(leads)]
        partner = leads[(index + 3 + index // len(leads)) % len(leads)]
        energy = energies[index]
        if profile.name == "ethiopian":
            meter = "4" if purpose in PACE else "6"
        elif profile.name == "house" or purpose in PACE:
            meter = "4"
        else:
            meter = "3" if purpose in GENTLE and index % 3 == 1 else "4"
        bpm = tempo(purpose, profile, energy, meter)
        parts = [profile.palette, f"featuring {lead} and {partner}", support]
        # Shift the mode each time the instruments come round again, so no pairing repeats.
        qenet = QENET[(index + index // len(leads)) % len(QENET)]
        if profile.name == "ethiopian":
            scale, words = qenet
            parts.append(f"{words} in the {scale} mode")
            if purpose in CALM:
                parts[2] = "soft melodic bass, no drums"
            if meter == "6":
                parts.append("lilting 6/8 rhythm")
        if mood:
            parts.append(mood)
        parts += [energy_words(energy), PURPOSE_WORDS.get(purpose, ""), "instrumental, no vocals"]
        caption = ", ".join(part for part in parts if part)
        lyrics = sections(profile, purpose, lead, partner, energy, index, count)
        phase = profile.chapter_phases[min(len(profile.chapter_phases) - 1,
                                           round(index * (len(profile.chapter_phases) - 1) / max(1, count - 1)))]
        if profile.name == "ethiopian":
            phase = qenet[0]
        chapter = f"{phase} · {lead[:1].upper()}{lead[1:]}"
        plans.append(CuePlan(index, caption, lyrics, bpm, keys[index], meter, lead, energy, chapter))
    return plans


def preview_plan(purpose, profile_name="general", mood="", seed=0):
    """One short cue with a clear two-part form, to judge the sound before an hour."""
    plan = plan_cues(4, purpose, profile_name, mood, seed)[2]
    lead = plan.lead
    plan.lyrics = f"[Intro - {lead}]\n\n[Theme - full arrangement]\n\n[Outro - {lead}, resolve]"
    return plan


def as_record(plan):
    return {key: value for key, value in asdict(plan).items() if key != "index"}
