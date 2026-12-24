"""Cue plans, variety checks, upload copy, and the AI workflow end to end against a fake ACE-Step."""
import json
import re
import wave

import numpy as np
import pytest
from PIL import Image

from scripts import ai_motion, ai_music, ai_stills
from scripts.ai_copy import description, tags, title_options  # noqa: F401
from scripts.ai_plan import PACE, plan_cues, preview_plan
from scripts.ai_quality import variety
from soundtrack.common import media_duration
from tests.fake_acestep import FakeACEStep, music

KEY = re.compile(r"^[A-G](#|b)? (major|minor)$")


@pytest.mark.parametrize("profile", ["general", "ethiopian", "house"])
@pytest.mark.parametrize("purpose", ["Study", "Sleeping", "Workout", "General listening"])
def test_every_cue_gets_its_own_plan(profile, purpose):
    plans = plan_cues(19, purpose, profile, seed=3)
    assert len({plan.chapter for plan in plans}) == 19
    assert len({(plan.caption, plan.lyrics) for plan in plans}) == 19
    assert len({plan.lead for plan in plans}) >= 5
    assert all(KEY.match(plan.key) and plan.meter in {"3", "4", "6"} for plan in plans)
    assert plans[-1].key == plans[0].key  # The hour resolves home.
    for plan in plans:
        tags = re.findall(r"^\[(.+)\]$", plan.lyrics, re.MULTILINE)
        assert tags[0].startswith("Intro") and tags[-1].startswith("Outro") and len(tags) >= 3
        assert "no vocals" in plan.caption and len(plan.caption) < 600
        if purpose in PACE:
            low, high = PACE[purpose]
            assert low <= plan.bpm <= high
    if purpose == "Sleeping":
        assert all(len(re.findall(r"^\[", plan.lyrics, re.MULTILINE)) == 3 for plan in plans)
        if profile != "house":
            assert all("no drums" in plan.caption for plan in plans)


def test_plans_differ_between_videos_and_keep_jargon_out():
    first, second = plan_cues(16, "Study", seed=1), plan_cues(16, "Study", seed=2)
    assert [plan.lead for plan in first] != [plan.lead for plan in second]
    for plan in first:
        assert not re.search(r"ninth|reharmon|chromatic|polyrhythm|inversion", plan.caption + plan.lyrics)
    assert "Ethio-jazz" in plan_cues(4, "Study", "ethiopian", seed=1)[0].caption
    assert preview_plan("Study").lyrics.count("[") == 3


def test_request_sends_structure_key_and_meter(monkeypatch):
    plan = plan_cues(4, "Walking", "ethiopian", seed=5)[1]
    body = ai_music.ACEStep(thinking=False).request(plan, 240, 99)
    assert body["lyrics"] == plan.lyrics and "[Intro" in body["lyrics"]
    assert body["key_scale"] == plan.key and body["time_signature"] == "4" and 95 <= body["bpm"] <= 115
    assert "thinking" not in body
    monkeypatch.setenv("ACESTEP_THINKING", "true")
    assert ai_music.ACEStep().request(plan, 240, 99)["thinking"] is True


def _samples(**options):
    raw = music(60, 4, **options)
    with wave.open(__import__("io").BytesIO(raw)) as handle:
        pcm = np.frombuffer(handle.readframes(handle.getnframes()), "<i2").reshape(-1, 2)
    return pcm[::8, 0].astype(np.float32) / 32768  # 6 kHz mono


def test_variety_flags_loops_but_not_changing_music_or_sleep():
    moving, stuck = variety(_samples()), variety(_samples(loop=True))
    assert not moving["loopy"] and moving["harmonic_change"] > 0.3
    assert stuck["loopy"] and stuck["repetition"] > 0.6
    assert not variety(_samples(loop=True), "Sleeping")["loopy"]


def test_copy_is_readable_and_within_youtube_limits():
    plans = [{"lead": "felt piano", "key": "A minor", "bpm": 72, "chapter": "Opening · Felt piano"},
             {"lead": "solo cello", "key": "C major", "bpm": 80, "chapter": "Rising · Solo cello"}]
    options = title_options("A Very Long Title For A Late Night Session In The City", "general", "Study",
                            3600, plans)
    assert len(options) == 5 and all(len(option) <= 100 for option in options)
    text = description("Night Study", "general", "Study", 3600, plans, [(0, "Opening"), (65 * 60, "Late")],
                       [], "stills")
    assert "1:05:00 Late" in text and "listening purpose" not in text and "felt piano and solo cello" in text
    assert sum(len(tag) + 1 for tag in tags("Night Study", "general", "Study", 3600, plans)) <= 480


def test_art_thumbnails_are_original_and_varied(tmp_path):
    paths = ai_motion.art_thumbnails(tmp_path, ["Deep Focus", "Lock In"], "House music · work", seed=2)
    assert len(paths) == 10
    images = [np.asarray(Image.open(path)) for path in paths[:3]]
    assert all(image.shape == (720, 1280, 3) for image in images)
    assert np.abs(images[0].astype(int) - images[1].astype(int)).mean() > 5


@pytest.fixture
def fake_server(monkeypatch):
    server = FakeACEStep()
    monkeypatch.setattr(ai_music, "SERVER", server.url)
    monkeypatch.setitem(ai_music.LENGTHS, 5, (3, 18, 45))
    monkeypatch.setattr(ai_music, "SHORT_SECONDS", 10)
    monkeypatch.setattr(ai_stills, "ETHIOPIAN_SECONDS", 4)
    monkeypatch.setattr(ai_motion, "BACKGROUND_PERIOD", 6)
    yield server
    server.close()


def test_ethiopian_mix_end_to_end(fake_server, tmp_path):
    history, out = tmp_path / "history", tmp_path / "out"
    history.mkdir()
    ai_music.main(["--title", "Ethiopian Night Sessions", "--profile", "ethiopian", "--purpose", "Study",
                   "--minutes", "5", "--history", str(history), "--record", str(tmp_path / "record.json"),
                   "--no-extra-photos", "--out", str(out)])
    assert len(fake_server.requests) == 3
    assert len({request["lyrics"] for request in fake_server.requests}) == 3
    assert all(request["time_signature"] == "6" for request in fake_server.requests)
    assert abs(media_duration(out / "original-music.mp4") - 45) < 0.2
    assert abs(media_duration(out / "short.mp4") - 10) < 0.2
    assert (out / "thumbnail.jpg").exists() and len(list(out.glob("thumbnail*.jpg"))) == 10
    record = json.loads((tmp_path / "record.json").read_text())
    assert len(record["cues"]) == 3 and all(cue["plan"]["chapter"] for cue in record["cues"])
    assert not list(history.glob("*.json"))  # The record goes where the workflow asked.
    quality = json.loads((out / "audio-quality.json").read_text())
    assert len(quality["cues"]) == 3 and quality["hour"]["keys"]
    assert -16.5 < quality["integrated_lufs"] < -11.5 and quality["true_peak_dbtp"] <= -0.9
    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["short"]["file"] == "short.mp4" and len(manifest["title_options"]) == 5
    from scripts.ai_report import report
    summary = report(out)
    assert "LUFS" in summary and "Tizita" in summary and summary.count("| ") > 6
    description_text = (out / "youtube-description.txt").read_text()
    assert "#EthioJazz" in description_text and "listening purpose" not in description_text


def test_house_text_mix_uses_original_artwork(fake_server, tmp_path):
    history, out = tmp_path / "history", tmp_path / "out"
    history.mkdir()
    ai_music.main(["--title", "Deep Focus", "--profile", "house", "--purpose", "Work / Focus",
                   "--preview", "--history", str(history), "--out", str(out)])
    assert abs(media_duration(out / "original-music.mp4") - 30) < 0.2
    assert len(list(out.glob("thumbnail*.jpg"))) == 10
    assert not (out / "short.mp4").exists()
    assert len(list(history.glob("*.json"))) == 1
    assert "TMDB" not in (out / "youtube-description.txt").read_text()


def test_hosted_batches_assemble_and_reject_a_changed_brief(fake_server, tmp_path):
    history, batches = tmp_path / "history", tmp_path / "batches"
    history.mkdir()
    common = ["--title", "Night Walk", "--purpose", "Walking", "--minutes", "5", "--history", str(history),
              "--plan-seed", "run-7"]
    for index in range(3):
        ai_music.main(common + ["--cue-index", str(index), "--out", str(batches / f"ai-cue-{index}")])
    plans = [json.loads((batches / f"ai-cue-{index}" / "cue.json").read_text())["plan"] for index in range(3)]
    assert len({plan["chapter"] for plan in plans}) == 3  # Every job used the same playlist plan.
    with pytest.raises(RuntimeError, match="different brief"):
        ai_music.main(["--title", "Other Title", "--purpose", "Walking", "--minutes", "5", "--history",
                       str(history), "--assemble", str(batches), "--out", str(tmp_path / "other")])
    out = tmp_path / "out"
    clip = tmp_path / "clip.mp4"
    import subprocess
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=24:d=40",
                    "-pix_fmt", "yuv420p", str(clip)], check=True)
    ai_music.main(common + ["--visual-mode", "footage", "--clips", str(clip), "--assemble", str(batches),
                            "--out", str(out)])
    manifest = json.loads((out / "manifest.json").read_text())
    assert [cue["chapter"] for cue in manifest["cues"]] == [plan["chapter"] for plan in plans]


def test_commons_search_keeps_licensed_sharp_photos_only(monkeypatch):
    import io

    rng = np.random.default_rng(1)
    ramp = np.linspace(40, 220, 1280)[None, :, None] + rng.normal(0, 30, (720, 1280, 3))
    photo = Image.fromarray(np.uint8(np.clip(np.broadcast_to(ramp, (720, 1280, 3)), 0, 255)))
    flat = Image.new("RGB", (1280, 720), (120, 120, 120))

    def encoded(image):
        buffer = io.BytesIO()
        image.save(buffer, "JPEG")
        return buffer.getvalue()

    def page(pageid, title, license_name, url):
        return {"pageid": pageid, "title": f"File:{title}", "index": pageid, "imageinfo": [{
            "url": url, "thumburl": url, "descriptionurl": f"https://commons/{pageid}", "mime": "image/jpeg",
            "width": 1600, "height": 900,
            "extmetadata": {"LicenseShortName": {"value": license_name}, "Artist": {"value": "<b>Someone</b>"}}}]}

    pages = {"1": page(1, "Lalibela.jpg", "CC BY-SA 4.0", "https://upload/photo.jpg"), "2": page(2, "Map of Ethiopia.jpg", "CC0", "https://upload/photo.jpg"),
             "3": page(3, "Gondar.jpg", "All rights reserved", "https://upload/photo.jpg"), "4": page(4, "Wall.jpg", "CC0", "https://upload/flat.jpg")}

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(request, timeout=0):
        url = request.full_url
        if url.startswith(ai_stills.COMMONS):
            return Response(json.dumps({"query": {"pages": pages}}).encode())
        return Response(encoded(photo if url.endswith("photo.jpg") else flat))

    monkeypatch.setattr(ai_stills, "urlopen", fake_urlopen)
    images, credits = ai_stills.commons_photos(["Ethiopia"], limit=5, per_query=3)
    assert [credit[1] for credit in credits] == ["https://commons/1"]
    assert "Someone" in credits[0][0] and "CC BY-SA 4.0" in credits[0][0]


def test_tmdb_stills_only_for_the_named_work():
    assert ai_stills._same_work("Interstellar (2014)", {"title": "Interstellar"})
    assert not ai_stills._same_work("City After Midnight", {"title": "Midnight in the City"})


def test_cue_lengths_leave_room_for_trimmed_fades_and_crossfades():
    for minutes, (count, cue, seconds) in ai_music.LENGTHS.items():
        if minutes:
            # Real cues lost about 7% to trimming; allow 9% plus a 4 s crossfade per join.
            assert count * cue * 0.91 - 4 * (count - 1) >= seconds, minutes


def test_stills_fall_back_to_broader_photo_searches(monkeypatch, tmp_path):
    asked = []

    def fake_commons(queries, limit=10, per_query=None):
        asked.append(list(queries))
        if len(asked) == 1:
            return [], []  # Nothing for the title itself.
        image = Image.new("RGB", (1280, 720), (90, 120, 150))
        return [(image, None, -1)] * 4, [(f"Photo {index}", f"https://commons/{index}") for index in range(4)]

    monkeypatch.setattr(ai_stills, "lookup", lambda title: None)
    monkeypatch.setattr(ai_stills, "commons_photos", fake_commons)
    monkeypatch.setattr(ai_stills, "motion_slideshow", lambda frames, scratch, seconds, seed, hold: "reel.mp4")
    out = tmp_path / "out"
    out.mkdir()
    reel, _, credits = ai_stills.still_presentation("City After Midnight", 1, 60, [], out, tmp_path, purpose="Study",
                                                    mood="rainy night, felt piano")
    assert reel == "reel.mp4" and len(credits) == 4
    assert asked[0] == ["City After Midnight"]
    assert asked[1][:2] == ["rainy night", "felt piano"] and "library reading room" in asked[1]


def test_looped_picture_is_extended_when_joins_come_out_short(tmp_path, monkeypatch):
    import subprocess

    import soundtrack.common

    clip = tmp_path / "chunk.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=24:d=4",
                    "-pix_fmt", "yuv420p", str(clip)], check=True)
    real = soundtrack.common.media_duration
    calls = []

    def short_first(path, stream=None):
        calls.append(path)
        length = real(path, stream)
        return length - 3 if len(calls) == 1 else length  # The first join comes out 3 s short.

    monkeypatch.setattr(soundtrack.common, "media_duration", short_first)
    reel = ai_motion._fill([(clip, 4.0)], 20, 0, tmp_path, "loop")
    assert len(calls) == 2 and real(reel, "v:0") >= 20.5
    assert "ACESTEP_GENERATION_TIMEOUT" in (__import__("pathlib").Path("scripts/setup-ace-cpu.sh").read_text())


def test_cinematic_uses_the_house_title_and_thumbnail_style(tmp_path):
    from scripts.ai_copy import title_options
    from scripts.ai_text import headlines_for

    plans = [{"lead": "felt piano"}]
    assert title_options("City After Midnight", "general", "Study", 3600, plans)[0] == \
        "City After Midnight — Cinematic Music to Study (1 Hour)"
    assert title_options("Late Night Build", "house", "Work / Focus", 3600, plans)[0] == \
        "Late Night Build — Deep House Mix to Focus (1 Hour)"
    photo = Image.new("RGB", (1600, 900), (200, 180, 150))
    paths = ai_motion.art_thumbnails(tmp_path, headlines_for("Sleeping", 1), "Cinematic music · for sleep", 1,
                                     count=2, photos=[photo])
    image = np.asarray(Image.open(paths[0]))
    assert image.shape == (720, 1280, 3) and image[:60].mean() < 120  # The photo is dimmed behind the text.


def test_descriptions_hold_only_the_opening_chapters_and_hashtags():
    from soundtrack.metadata import describe

    plans = [{"lead": "felt piano", "key": "A minor", "bpm": 72}, {"lead": "solo cello", "key": "C major", "bpm": 80},
             {"lead": "French horn", "key": "E minor", "bpm": 76}]
    chapters = [(0, "Opening · Felt piano"), (1200, "Rising · Solo cello")]
    house = description("Late Night Build", "house", "Work / Focus", 3600, plans, chapters, [], "text")
    blocks = house.strip().split("\n\n")
    assert len(blocks) == 3 and blocks[1].startswith("0:00 Opening") and blocks[2].startswith("#")
    for unwanted in ("About the music", "Keys:", "Tempo", "ACE-Step", "Chapters", "Mood:"):
        assert unwanted not in house
    photos = [("Lalibela (Someone, CC BY-SA 4.0)", "https://commons.wikimedia.org/wiki/File:L.jpg"),
              ("Film — TMDB stills", "https://www.themoviedb.org/movie/1")]
    stills = description("Addis Coffee Hour", "ethiopian", "Study", 3600, plans, chapters, photos, "stills")
    assert stills.strip().split("\n\n")[-1] == "Photos (Wikimedia Commons): Lalibela (Someone, CC BY-SA 4.0)"
    soundtrack = describe("Interstellar (2014)", 3600, "album", "Hans Zimmer", chapters, [], [("Track", "u")], [])
    assert "Audio sources" not in soundtrack and "respective owners" not in soundtrack
    assert len(soundtrack.strip().split("\n\n")) == 3


def test_publish_job_scripts_need_only_numpy():
    """The publish job installs numpy alone; its scripts must not pull in Pillow, OpenCV or the like."""
    import subprocess
    import sys

    blocked = "; ".join(f"sys.modules[{name!r}] = None" for name in ("PIL", "cv2", "googleapiclient"))
    subprocess.run([sys.executable, "-c", f"import sys; {blocked}; import scripts.ai_history, scripts.ai_report"],
                   check=True)


def test_stills_never_fail_for_want_of_photos(monkeypatch, tmp_path):
    monkeypatch.setattr(ai_stills, "lookup", lambda title: None)
    monkeypatch.setattr(ai_stills, "commons_photos", lambda *args, **kwargs: ([], []))
    monkeypatch.setattr(ai_motion, "BACKGROUND_PERIOD", 4)
    out = tmp_path / "out"
    out.mkdir()
    reel, text, credits = ai_stills.still_presentation("Epic Focus", 1, 6, [], out, tmp_path, purpose="Gaming")
    assert reel.exists() and credits == [] and len(list(out.glob("thumbnail*.jpg"))) == 10
