"""Motivational typography for house mixes: messages over a slowly moving colour field."""
import random

from soundtrack.thumbnails import frame_to_canvas, tmdb_frames
from soundtrack.tmdb import lookup
from scripts.ai_copy import FOR
from scripts.ai_motion import art_thumbnails, gradient_loop, message_timeline

# Short, plain prompts. A long session moves through all of them in order, so none repeats.
MESSAGES = (
    "Pick one thing and start.", "Give this task your full attention.", "Let the other tabs wait.",
    "Give yourself a few quiet minutes.", "Find a rhythm you can keep.", "Finish the task in front of you.",
    "Take a breath. Find your pace.", "Stay with the next small step.", "Give the hard part another try.",
    "Set distractions aside.", "Return to what matters.", "Carry that focus into the next task.",
    "Choose the smallest useful next step.", "Make your workspace quieter.",
    "Give the next ten minutes to one task.", "Save the next idea for later.", "Let the beat carry the pace.",
    "Work through one loose end.", "Pause before switching tasks.", "Keep your hands on the job at hand.",
    "Return to the last thing you were doing.", "Notice when your attention drifts.",
    "Finish the sentence before starting another.", "Leave room to think.",
    "Write down a distraction instead of following it.", "Stay with the problem a little longer.",
    "You only need to take the next step.", "Check the work in front of you.",
    "Keep the part that works and move on.", "Slow down before you speed up.",
    "Build a little more than you planned.", "Put one unfinished thing in order.",
    "Drink some water. Then keep going.", "Close what you don't need.", "Progress, not perfection.",
    "One clear hour beats a scattered day.", "Do the next thing well.", "Momentum starts small.",
    "The draft can be rough.", "Make it work, then make it better.", "Steady beats fast.",
    "You've done harder things.", "Name the next step out loud.", "Trust the routine.",
    "Clear the small stuff, then go deep.", "Hold the thought. Finish this first.",
    "Good work takes the time it takes.", "Relax your shoulders.", "Stay curious about the problem.",
    "Every minute here counts.", "Halfway there. Keep the pace.", "Look at how far you've come.",
    "Tidy one thing before you stop.", "Make the final minutes count.",
    "Leave yourself a clear next step.", "Give the last task the same care as the first.",
    "Take stock of what you finished.", "Stretch. Breathe. Last push.", "Wrap up one thing completely.",
    "Well done. Rest is part of the work.",
)
HEADLINES = {
    "Work / Focus": ("Deep Focus", "Lock In", "Deep Work", "One Task", "Flow State", "No Distractions",
                     "Back To Work", "Stay Focused", "Build Mode", "Head Down"),
    "Study": ("Study Mode", "Deep Focus", "Lock In", "Exam Season", "Study With Me", "One Chapter",
              "Stay Sharp", "Focus Hour", "Library Mode", "Keep Going"),
    "Workout": ("Push Harder", "No Days Off", "Beast Mode", "One More Rep", "Train Hard", "Go Again",
                "Full Send", "Power Hour", "Stay Strong", "Earn It"),
    "Running": ("Keep Running", "Run Free", "Pace Up", "Long Run", "Stay Moving", "Run Mode",
                "Go Further", "Mile After Mile", "Run Strong", "Find Your Pace"),
}
DEFAULT_HEADLINES = ("Deep Focus", "Lock In", "Find Your Flow", "Stay Present", "Tune Out",
                     "Night Drive", "After Hours", "Late Night Work", "In The Zone", "Keep Going")
PALETTE = {"Workout": "amber", "Running": "amber", "Sleeping": "midnight", "Meditation": "forest",
           "Study": "midnight", "Relaxation": "forest"}


def session_messages(seconds):
    """Enough distinct messages for roughly one per minute, never repeating within a video."""
    if seconds <= 60:
        return list(MESSAGES[:3])
    count = max(4, min(len(MESSAGES), round(seconds / 60)))
    if count == len(MESSAGES):
        return list(MESSAGES)
    # Spread the picks through the list so the session still opens, builds and closes.
    step = (len(MESSAGES) - 1) / (count - 1)
    return [MESSAGES[round(index * step)] for index in range(count)]


def text_presentation(title, purpose, output, scratch, seconds, seed, thumbnail_movie=""):
    """(background reel, message overlay, visual credits, thumbnail paths)."""
    headlines = list(HEADLINES.get(purpose, DEFAULT_HEADLINES))
    random.Random(seed).shuffle(headlines)
    credits, thumbnails = [], []
    if thumbnail_movie:
        info = lookup(thumbnail_movie)
        stills, _ = tmdb_frames(info, scratch / "thumbnail-stills") if info and info["backdrops"] else ([], False)
        faces = [frame for frame in stills if frame[1] is not None]
        if faces:
            thumbnails = _still_thumbnails(output, faces, headlines)
            credits.append((f"{info['title']} — TMDB movie stills",
                            f"https://www.themoviedb.org/{info['kind']}/{info['id']}/images/backdrops"))
        else:
            print(f"No usable TMDB stills for {thumbnail_movie!r}; using original artwork.", flush=True)
    if not thumbnails:
        thumbnails = art_thumbnails(output, headlines, f"House music · for {FOR.get(purpose, 'listening').lower()}", seed)
    background = gradient_loop(scratch / "background", seconds, PALETTE.get(purpose, "teal"))
    overlay = message_timeline(session_messages(seconds), seconds, scratch / "messages", label=title)
    return background, overlay, credits, thumbnails


def _still_thumbnails(output, frames, headlines):
    """Optional: a movie still with a headline band, when the user names a thumbnail movie."""
    from PIL import Image, ImageDraw, ImageEnhance, ImageOps

    from soundtrack.common import HEIGHT, WIDTH
    from soundtrack.visuals import typeface

    band_top = round(HEIGHT * 0.78)
    paths = []
    for index, message in enumerate(headlines):
        photo, face_box, _ = frames[index % len(frames)]
        crop, _ = frame_to_canvas(photo, face_box, "centre")
        still = ImageEnhance.Color(ImageOps.fit(crop, (WIDTH, band_top), centering=(0.5, 0.26))).enhance(0.8)
        image = Image.new("RGB", (WIDTH, HEIGHT), (8, 30, 40))
        image.paste(still, (0, 0))
        for size in range(84, 31, -2):
            face = typeface("Medium", size)
            if face.getlength(message) <= WIDTH * 0.85:
                break
        ImageDraw.Draw(image).text((WIDTH / 2, (band_top + HEIGHT) / 2), message,
                                   fill=(246, 245, 232), font=face, anchor="mm")
        path = output / ("thumbnail.jpg" if index == 0 else f"thumbnail-{index + 1}.jpg")
        image.save(path, quality=94)
        paths.append(path)
    return paths
