"""Motivational typography for house mixes: messages over a slowly moving colour field."""
import random

from soundtrack.thumbnails import frame_to_canvas, tmdb_frames
from soundtrack.tmdb import lookup
from scripts.ai_copy import FOR
from scripts.ai_motion import art_thumbnails, gradient_loop, message_timeline

# Short, punchy lines in the order an hour of work feels: commit, settle in, push through
# the middle, finish strong, rest. A one-hour mix shows every line once, about one a minute.
MESSAGES = (
    # Start: commit to the hour.
    "This hour belongs to you.", "Start now. Not later.", "Phone down. Mind on.",
    "One task. Full attention.", "Make today count.", "Show up for yourself.",
    "Your future is built in hours like this one.", "Nobody is coming to do it for you.",
    "Small steps. Every single day.", "Focus is your superpower.",
    # Settle in: build the habit.
    "Consistency beats motivation.", "Discipline is doing it anyway.", "Do it tired. Do it anyway.",
    "Quiet the noise. Do the work.", "Progress over perfection.", "Every expert was once a beginner.",
    "Hard work compounds.", "Be better than yesterday.", "No shortcuts. Just work.",
    "Your effort today is your result tomorrow.", "Win the hour. Win the day.",
    # The middle: push through.
    "Stay locked in.", "Push through the resistance.", "Great things take time. Keep going.",
    "You are closer than you think.", "Bet on yourself.", "Effort is never wasted.",
    "Prove yourself right.", "Stay patient. Stay consistent.", "Doubt quits. You don't.",
    "Build the life you keep imagining.", "Pressure makes diamonds.",
    "Focus on the next step.", "Make progress you can be proud of.", "Keep the momentum.",
    "You didn't come this far to stop.", "Halfway there. Don't slow down.",
    "This is where most people quit. Not you.", "Discomfort means growth.",
    "Your future self is watching.",
    # Finish strong.
    "Strong finish starts now.", "One more push.", "Finish what you started.",
    "Champions are made when no one is watching.", "Stay hungry. Stay focused.",
    "Almost there. Stay locked in.", "Leave nothing unfinished.", "Earn your rest.",
    "Last stretch. Give it everything.", "Make the final minutes count.",
    "Every minute counted.", "You kept your promise to yourself.",
    # Rest.
    "You showed up. That's what matters.", "Proud of the work you put in.",
    "Discipline today. Freedom tomorrow.", "Rest well. Come back stronger.",
    "Same time tomorrow?", "The work is done. Well done.",
    "Tomorrow, we go again.", "Keep building.",
)
TRAINING = (
    "Warm up. Lock in.", "Your body can. Convince your mind.", "Start strong.",
    "Earn it today.", "No excuses. Just reps.", "Breathe. Focus. Go.", "Find your rhythm.",
    "Stronger than yesterday.", "Sweat now. Shine later.", "Every rep counts.",
    "Pain is temporary. Pride lasts.", "Push the pace.", "Don't stop now.",
    "Discipline over comfort.", "You are built for this.", "Halfway. Keep moving.",
    "Dig deeper.", "One more round.", "Stay hard. Stay focused.", "Run your own race.",
    "Make the last part your best part.", "Leave it all here.", "Finish strong.",
    "Last push. Everything you have.", "You did the work.", "Recover. Come back stronger.",
)
TRAINING_PURPOSES = {"Workout", "Running", "Walking"}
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
HEADLINES.update({
    "Sleeping": ("Sleep Well", "Deep Sleep", "Rest Now", "Let Go", "Quiet Night", "Drift Off",
                 "Calm Mind", "Slow Down", "Good Night", "Breathe Out"),
    "Reading": ("Reading Hour", "One More Chapter", "Get Lost", "Quiet Pages", "Read Deep",
                "Slow Reading", "Story Time", "Calm Focus", "Book Night", "Turn The Page"),
    "Relaxation": ("Unwind", "Breathe", "Slow Down", "Let Go", "Calm Down", "Peace Of Mind",
                   "Easy Evening", "Reset", "Take A Break", "Soft Hours"),
    "Meditation": ("Be Still", "Breathe In", "Inner Peace", "Quiet Mind", "Let Go", "Stillness",
                   "Present Moment", "Calm Within", "Just Breathe", "Slow Down"),
    "Gaming": ("Game On", "Level Up", "Boss Fight", "Final Quest", "Epic Mode", "Player One",
               "Next Level", "Victory", "One More Run", "Legend Mode"),
    "General listening": ("Cinematic", "Epic Hour", "Golden Hour", "Night Drive", "Dream Big",
                          "Main Character", "Into The Sky", "Feel It", "Wonder", "Escape"),
})
DEFAULT_HEADLINES = ("Deep Focus", "Lock In", "Find Your Flow", "Stay Present", "Tune Out",
                     "Night Drive", "After Hours", "Late Night Work", "In The Zone", "Keep Going")
PALETTE = {"Workout": "amber", "Running": "amber", "Sleeping": "midnight", "Meditation": "forest",
           "Study": "midnight", "Relaxation": "forest"}


def headlines_for(purpose, seed):
    """Ten thumbnail headlines for the purpose, in an order set by the seed."""
    headlines = list(HEADLINES.get(purpose, DEFAULT_HEADLINES))
    random.Random(seed).shuffle(headlines)
    return headlines


def session_messages(seconds, purpose="Work / Focus"):
    """Enough distinct messages for roughly one per minute, never repeating within a video."""
    pool = TRAINING if purpose in TRAINING_PURPOSES else MESSAGES
    if seconds <= 60:
        return list(pool[:3])
    count = max(4, min(len(pool), round(seconds / 60)))
    if count == len(pool):
        return list(pool)
    # Spread the picks through the list so the session still opens, builds and closes.
    step = (len(pool) - 1) / (count - 1)
    return [pool[round(index * step)] for index in range(count)]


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
    overlay = message_timeline(session_messages(seconds, purpose), seconds, scratch / "messages", label=title)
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
