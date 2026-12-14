"""Find the memorable characters in trailers and clips, and pick their best scenes.

Pipeline:
1. Ask Wikidata for the work's characters so YouTube can be searched for their scenes.
2. Decode each video once: detect shot cuts, and sample two frames a second for exposure,
   sharpness, and faces (OpenCV YuNet detector + SFace recogniser, pinned by hash).
3. Group faces by identity across all videos. Characters who appear most often and largest,
   across the most videos, rank as the main characters.
4. Score each shot by how well it shows a main character, build 5-10 second windows that
   start and end on shot cuts, and choose a varied set across characters and sources.
"""
from dataclasses import dataclass, field
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request

import numpy as np
from PIL import Image

from .common import FFMPEG, YEAR
from .sources import download_uploads, matching_uploads

ZOO_COMMIT = "48b10fa505aeb51fbd127fc60a5c660040e823b7"
MODELS = {
    "detector": ("face_detection_yunet/face_detection_yunet_2023mar.onnx",
                 "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"),
    "recognizer": ("face_recognition_sface/face_recognition_sface_2021dec.onnx",
                   "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"),
}
MODEL_DIR = Path(os.environ.get("SOUNDTRACK_MODEL_DIR") or Path.home() / ".cache" / "soundtrack-models")
SAMPLE_FPS = 2
FRAME_W, FRAME_H = 640, 360
SAME_PERSON = 0.40  # SFace cosine similarity; the model authors suggest 0.363.
PERSON_WEIGHTS = (1.0, 0.88, 0.78, 0.7)
ANALYSE_SECONDS = 900
USER_AGENT = "soundtrack-video/1.0 (open-source renderer)"

SCENE_WORDS = {"scene", "scenes", "scenepack", "clip", "clips", "trailer", "teaser", "moment", "moments"}
NOT_SCENES = {
    "reaction", "reacts", "fan", "remake", "recap", "breakdown", "concept", "soundtrack", "gameplay",
    "review", "parody", "explained", "explain", "ai", "interview", "featurette", "behind", "bts",
    "making", "premiere", "podcast", "press", "junket", "cast", "edit", "amv", "shorts", "lego",
    "animatic", "cosplay", "theory", "theories", "ranking", "ranked", "analysis", "deleted",
}
# Trailers cut fast and carry title cards and logos; they are only a fallback.
TRAILERS = {"trailer", "trailers", "teaser", "spot"}
VIDEO_FORMAT = "bestvideo[height<=720][vcodec^=avc1]/bestvideo[height<=720]/best[height<=720]"


# --------------------------------------------------------------------------- characters

def _wikidata(params):
    url = "https://www.wikidata.org/w/api.php?" + urllib.parse.urlencode({**params, "format": "json"})
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.load(response)


def pick_work(ids, entities, year=None):
    """First search hit described as a film or series, matching the year when one is given."""
    kinds = re.compile(r"\b(film|movie|series|television|tv|anime|miniseries|show|sitcom|drama)\b")
    for item in ids:
        entity = entities.get(item, {})
        description = entity.get("descriptions", {}).get("en", {}).get("value", "").casefold()
        if not kinds.search(description):
            continue
        if year:
            dates = [claim.get("mainsnak", {}).get("datavalue", {}).get("value", {}).get("time", "")
                     for claim in entity.get("claims", {}).get("P577", [])]
            if year not in description and not any(date[1:5] == year for date in dates):
                continue
        return item
    return None


def character_ids(entity):
    """Character items from cast-member role qualifiers, then the work's character list."""
    found = []
    claims = entity.get("claims", {})
    for claim in claims.get("P161", []):
        for qualifier in claim.get("qualifiers", {}).get("P453", []):
            value = qualifier.get("datavalue", {}).get("value", {})
            if isinstance(value, dict) and value.get("id"):
                found.append(value["id"])
    for claim in claims.get("P674", []):
        value = claim.get("mainsnak", {}).get("datavalue", {}).get("value", {})
        if isinstance(value, dict) and value.get("id"):
            found.append(value["id"])
    return list(dict.fromkeys(found))


def related_ids(entity):
    """Series the work belongs to (P179) and the works it follows or precedes (P155, P156)."""
    series, neighbours = [], []
    claims = entity.get("claims", {})
    for prop, bucket in (("P179", series), ("P155", neighbours), ("P156", neighbours)):
        for claim in claims.get(prop, []):
            value = claim.get("mainsnak", {}).get("datavalue", {}).get("value", {})
            if isinstance(value, dict) and value.get("id"):
                bucket.append(value["id"])
    return series, neighbours


def series_parts(entity):
    parts = []
    for claim in entity.get("claims", {}).get("P527", []):
        value = claim.get("mainsnak", {}).get("datavalue", {}).get("value", {})
        if isinstance(value, dict) and value.get("id"):
            parts.append(value["id"])
    return parts


def _labels(ids):
    if not ids:
        return {}
    entities = _wikidata({"action": "wbgetentities", "ids": "|".join(ids[:50]), "props": "labels",
                          "languages": "en"}).get("entities", {})
    return {item: entities.get(item, {}).get("labels", {}).get("en", {}).get("value", "") for item in ids}


def work_details(title, limit=4):
    """(main character names, titles of other works in the same series, popularity), best effort.

    Popularity is the number of Wikipedia language editions with an article on the work.

    The other titles let searches leave out sequels and prequels, whose music and scenes
    belong to a different film.
    """
    year = next(iter(YEAR.findall(title)), None)
    name = re.sub(r"[\s(\[]*\b(?:19|20)\d{2}\b[)\]]*", " ", title).strip() or title
    try:
        found = _wikidata({"action": "wbsearchentities", "search": name, "language": "en",
                           "type": "item", "limit": 8}).get("search", [])
        ids = [item["id"] for item in found]
        if not ids:
            return [], [], 0
        entities = _wikidata({"action": "wbgetentities", "ids": "|".join(ids),
                              "props": "claims|descriptions|sitelinks", "languages": "en"}).get("entities", {})
        work = pick_work(ids, entities, year)
        if not work:
            return [], [], 0
        entity = entities.get(work, {})
        popularity = sum(1 for key in entity.get("sitelinks", {}) if key.endswith("wiki")
                         and key not in {"commonswiki", "specieswiki", "metawiki"})
        roles = character_ids(entity)
        role_labels = _labels(roles[:30])
        series, neighbours = related_ids(entity)
        siblings = list(neighbours)
        if series:
            series_entities = _wikidata({"action": "wbgetentities", "ids": "|".join(series[:5]),
                                         "props": "claims", "languages": "en"}).get("entities", {})
            for item in series[:5]:
                siblings += series_parts(series_entities.get(item, {}))
        siblings = [item for item in dict.fromkeys(siblings) if item != work]
        sibling_labels = _labels(siblings)
    except Exception as error:  # Network or format problems only cost the targeted searches.
        print(f"Wikidata lookup skipped: {error}", file=sys.stderr)
        return [], [], 0
    names = []
    for role in roles:
        label = re.sub(r"\s*\(.*?\)\s*", " ", role_labels.get(role, "")).strip()
        if label and label.casefold() != name.casefold() and label not in names:
            names.append(label)
    others = [label for label in sibling_labels.values() if label]
    print(f"Characters from Wikidata: {', '.join(names[:limit]) or 'none'}.", flush=True)
    if others:
        print(f"Leaving out other works in the series: {'; '.join(others[:8])}.", flush=True)
    print(f"Wikipedia editions with an article: {popularity}.", flush=True)
    return names[:limit], others, popularity


def characters_for(title, limit=4):
    return work_details(title, limit)[0]


def gather(title, scratch, characters=(), others=(), *, max_videos=10):
    """Download long scene compilations and clips featuring the named characters.

    Longer uploads come first: a scene pack holds many clean shots, where a trailer has a
    few seconds between title cards. Trailers are searched only when too little else is found.
    """
    queries = ["scene pack", "best scenes"]
    queries += [f"{character} scenes" for character in characters[:4]]
    queries += ["all scenes", "official clip"]
    candidates = matching_uploads(title, queries, SCENE_WORDS, NOT_SCENES | TRAILERS, (30, 1500),
                                  interleave=True, others=others, prefer_long=True)
    files, credits = download_uploads(candidates, scratch, VIDEO_FORMAT, max_videos, max_videos * 720,
                                      max_videos + 8, timeout=420, deadline_minutes=15, max_size="700M")
    if len(files) < 3:
        trailers = matching_uploads(title, ["official trailer"], SCENE_WORDS, NOT_SCENES, (20, 400),
                                    others=others)
        trailers = [item for item in trailers if item[0] not in {path.stem for path in files}]
        more, more_credits = download_uploads(trailers, scratch, VIDEO_FORMAT, 3 - len(files), 900, 6,
                                              timeout=300)
        files, credits = files + more, credits + more_credits
    return files, credits


# --------------------------------------------------------------------------- analysis

@dataclass
class Face:
    video: int
    time: float
    box: tuple  # x, y, w, h in the 640x360 analysis frame
    area: float
    quality: float
    frontal: float
    embedding: object = None
    person: int = -1


@dataclass
class Video:
    path: Path
    duration: float
    credit: tuple
    size: tuple
    cuts: list
    times: np.ndarray = field(default_factory=lambda: np.zeros(0))
    quality: np.ndarray = field(default_factory=lambda: np.zeros(0))


@dataclass
class Analysis:
    videos: list
    faces: list
    people: list  # [(person id, importance, face count)] most important first
    recognised: bool


def _sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def load_models():
    """YuNet detector and SFace recogniser, downloaded once and verified. (None, None) on failure."""
    if os.environ.get("SOUNDTRACK_FACE_MODELS") == "0":
        return None, None
    import cv2

    try:
        MODEL_DIR.mkdir(parents=True, exist_ok=True)
        paths = {}
        for key, (relative, digest) in MODELS.items():
            path = MODEL_DIR / Path(relative).name
            if not path.exists() or _sha256(path) != digest:
                url = f"https://media.githubusercontent.com/media/opencv/opencv_zoo/{ZOO_COMMIT}/models/{relative}"
                partial = path.with_suffix(".part")
                request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(request, timeout=120) as response, partial.open("wb") as out:
                    shutil.copyfileobj(response, out)
                if _sha256(partial) != digest:
                    partial.unlink()
                    raise ValueError(f"checksum mismatch for {path.name}")
                partial.replace(path)
            paths[key] = path
        detector = cv2.FaceDetectorYN.create(str(paths["detector"]), "", (FRAME_W, FRAME_H), 0.7, 0.3, 5000)
        recognizer = cv2.FaceRecognizerSF.create(str(paths["recognizer"]), "")
        return detector, recognizer
    except Exception as error:
        print(f"Face recognition models unavailable ({error}); using basic face detection.", file=sys.stderr)
        return None, None


def _probe(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height:format=duration", "-of", "json", str(path)],
        capture_output=True, text=True,
    )
    if result.returncode:
        return None
    details = json.loads(result.stdout or "{}")
    streams = details.get("streams") or []
    try:
        duration = float(details["format"]["duration"])
        width, height = int(streams[0]["width"]), int(streams[0]["height"])
    except (KeyError, ValueError, IndexError, TypeError):
        return None
    if not math.isfinite(duration) or duration < 4 or width < 32 or height < 32:
        return None
    return duration, (width, height)


def _frontal(row):
    """1 for a face looking at the camera, falling toward 0 in profile (YuNet landmarks)."""
    right_eye, left_eye, nose = row[4:6], row[6:8], row[8:10]
    span = abs(left_eye[0] - right_eye[0])
    if span < 1:
        return 0.0
    offset = abs(nose[0] - (left_eye[0] + right_eye[0]) / 2) / span
    return float(max(0.0, 1 - offset * 2.2))


def _faces_in(frame, gray, detector, recognizer, cascade):
    found = []
    if detector is not None:
        detector.setInputSize((frame.shape[1], frame.shape[0]))
        _, rows = detector.detect(frame)
        for row in rows if rows is not None else []:
            x, y, w, h = (float(v) for v in row[:4])
            if w < 28 or h < 28:
                continue
            embedding = recognizer.feature(recognizer.alignCrop(frame, row)).flatten().astype(np.float32)
            embedding /= max(float(np.linalg.norm(embedding)), 1e-6)
            found.append(((x, y, w, h), float(row[-1]), _frontal(row), embedding))
    else:
        for x, y, w, h in cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(36, 36)):
            found.append(((float(x), float(y), float(w), float(h)), 0.9, 0.8, None))
    return found


def _analyse_video(index, path, credit, detector, recognizer, cascade, log):
    import cv2

    probe = _probe(path)
    if probe is None:
        return None, []
    duration, size = probe
    duration = min(duration, ANALYSE_SECONDS)
    scale = (f"fps={SAMPLE_FPS},scale={FRAME_W}:{FRAME_H}:force_original_aspect_ratio=decrease,"
             f"pad={FRAME_W}:{FRAME_H}:(ow-iw)/2:(oh-ih)/2,format=bgr24")
    graph = f"[0:v]split[cuts][frames];[cuts]scale=320:-2,select='gt(scene,0.30)',showinfo,nullsink;[frames]{scale}[out]"
    with log.open("w") as errors:
        process = subprocess.Popen(
            ["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "info", "-t", str(duration), "-i", str(path),
             "-filter_complex", graph, "-map", "[out]", "-f", "rawvideo", "pipe:"],
            stdout=subprocess.PIPE, stderr=errors,
        )
        frame_bytes = FRAME_W * FRAME_H * 3
        times, quality, faces = [], [], []
        sample = 0
        while True:
            buffer = process.stdout.read(frame_bytes)
            if len(buffer) < frame_bytes:
                break
            frame = np.frombuffer(buffer, np.uint8).reshape(FRAME_H, FRAME_W, 3)
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            moment = sample / SAMPLE_FPS
            sample += 1
            exposure = float(gray.mean())
            sharpness = min(1.0, cv2.Laplacian(gray, cv2.CV_64F).var() / 250)
            usable = 1.0 if 32 < exposure < 215 else 0.25
            times.append(moment)
            quality.append(usable * (0.35 + 0.65 * sharpness))
            for (x, y, w, h), confidence, frontal, embedding in _faces_in(frame, gray, detector, recognizer, cascade):
                x0, y0 = max(0, int(x)), max(0, int(y))
                crop = gray[y0:int(y + h), x0:int(x + w)]
                crisp = min(1.0, cv2.Laplacian(crop, cv2.CV_64F).var() / 180) if crop.size else 0.0
                lit = 1.0 if 40 < float(crop.mean() if crop.size else 0) < 225 else 0.4
                faces.append(Face(index, moment, (x, y, w, h), w * h / (FRAME_W * FRAME_H),
                                  confidence * (0.3 + 0.7 * crisp) * lit, frontal, embedding))
        process.stdout.close()
        process.wait()
    cuts = sorted({round(float(t), 3) for t in re.findall(r"pts_time:([0-9.]+)", log.read_text(errors="replace"))
                   if 0.3 < float(t) < duration - 0.3})
    if not times:
        return None, []
    video = Video(path, duration, credit, size, [0.0] + cuts + [duration],
                  np.array(times), np.array(quality))
    return video, faces


def cluster(faces):
    """Assign each face a person id by greedy cosine clustering; return people by importance."""
    centroids, members = [], []
    for face in sorted((f for f in faces if f.embedding is not None), key=lambda f: -f.quality * f.area):
        if centroids:
            similarity = np.stack(centroids) @ face.embedding
            best = int(np.argmax(similarity))
            if similarity[best] >= SAME_PERSON:
                members[best].append(face)
                total = centroids[best] * (len(members[best]) - 1) + face.embedding
                centroids[best] = total / max(float(np.linalg.norm(total)), 1e-6)
                face.person = best
                continue
        centroids.append(face.embedding.copy())
        members.append([face])
        face.person = len(centroids) - 1
    ranked = []
    for person, group in enumerate(members):
        videos = len({face.video for face in group})
        importance = sum(math.sqrt(face.area) * (0.4 + 0.6 * face.quality) for face in group)
        ranked.append((person, importance * (1 + 0.5 * (videos - 1)), len(group)))
    ranked.sort(key=lambda item: -item[1])
    # Renumber so person 0 is the most important.
    order = {old: new for new, (old, _, _) in enumerate(ranked)}
    for face in faces:
        if face.person >= 0:
            face.person = order[face.person]
    return [(order[old], importance, count) for old, importance, count in ranked]


def analyse(files, credits, scratch):
    if not files:
        return Analysis([], [], [], False)
    import cv2

    detector, recognizer = load_models()
    cascade = None
    if detector is None:
        cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    videos, faces = [], []
    scratch.mkdir(parents=True, exist_ok=True)
    for path, credit in zip(files, credits):
        video, found = _analyse_video(len(videos), Path(path), credit, detector, recognizer, cascade,
                                      scratch / f"analysis-{len(videos)}.log")
        if video is None:
            print(f"Skipping unreadable footage {credit[0]!r}.", file=sys.stderr)
            continue
        videos.append(video)
        faces += found
    people = cluster(faces) if detector is not None else []
    main = [person for person, _, count in people if count >= 3][:len(PERSON_WEIGHTS)]
    print(f"Analysed {len(videos)} videos: {len(faces)} faces, {len(people)} people, "
          f"{len(main)} main characters.", flush=True)
    return Analysis(videos, faces, [p for p in people if p[0] in main], detector is not None)


# --------------------------------------------------------------------------- scenes

@dataclass
class Window:
    video: int
    start: float
    end: float
    score: float
    person: int


def _weight(person, recognised):
    if not recognised:
        return 0.75  # Without identities every face counts the same.
    return PERSON_WEIGHTS[person] if 0 <= person < len(PERSON_WEIGHTS) else 0.25


def candidate_windows(analysis, shortest=5.0, longest=10.0, base_weight=0.15):
    main = {person for person, _, _ in analysis.people}
    by_video = {}
    for face in analysis.faces:
        by_video.setdefault(face.video, []).append(face)
    windows = []
    for index, video in enumerate(analysis.videos):
        # Trailers open on logos and close on title cards and credits.
        lo, hi = max(1.0, video.duration * 0.03), min(video.duration - 2.0, video.duration * 0.92)
        shots = [(a, b) for a, b in zip(video.cuts, video.cuts[1:]) if b > lo and a < hi]
        if not shots:
            continue
        faces = by_video.get(index, [])
        scores, owners = [], []
        for a, b in shots:
            inside = video.quality[(video.times >= a) & (video.times < b)]
            base = float(inside.mean()) if inside.size else 0.0
            best, owner = 0.0, -1
            for face in faces:
                if a <= face.time < b:
                    person = face.person if face.person in main else -1
                    value = (_weight(person, analysis.recognised) * min(1.0, math.sqrt(face.area) * 3.2)
                             * (0.45 + 0.55 * face.quality) * (0.7 + 0.3 * face.frontal))
                    if value > best:
                        best, owner = value, person
            scores.append(base_weight * base + best)
            owners.append(owner)
        for first in range(len(shots)):
            start = max(shots[first][0], lo)
            if shots[first][1] - start < 0.8:
                continue  # Don't open a scene on a flash cut.
            total, weight, credit = 0.0, 0.0, {}
            end = start
            for shot in range(first, len(shots)):
                a, b = max(shots[shot][0], start), min(shots[shot][1], hi, start + longest)
                if b <= a:
                    break
                total += scores[shot] * (b - a)
                weight += b - a
                credit[owners[shot]] = credit.get(owners[shot], 0) + scores[shot] * (b - a)
                end = b
                if end - start >= shortest:
                    break  # End on a cut once the scene is long enough.
            length = end - start
            if length < min(shortest, 3.0):
                continue
            cut_count = sum(1 for cut in video.cuts if start < cut < end)
            pace = 1.0 if cut_count / length < 0.9 else 0.85  # Rapid montages read as noise.
            person = max(credit, key=credit.get) if credit else -1
            windows.append(Window(index, round(start, 3), round(end, 3),
                                  float(total / weight * pace), int(person)))
    return windows


def choose(windows, count):
    """Greedy pick of strong, non-overlapping windows, varied across characters and sources."""
    chosen, people, sources = [], {}, {}
    pool = list(windows)
    while pool and len(chosen) < count:
        def value(window):
            return (window.score * 0.72 ** people.get(window.person, 0)
                    * 0.85 ** sources.get(window.video, 0))

        best = max(pool, key=value)
        chosen.append(best)
        people[best.person] = people.get(best.person, 0) + 1
        sources[best.video] = sources.get(best.video, 0) + 1
        pool = [w for w in pool if w.video != best.video or w.end + 2 <= best.start or w.start >= best.end + 2]
    return chosen


# --------------------------------------------------------------------------- stills

def still(path, moment):
    with tempfile.TemporaryDirectory() as temp:
        target = Path(temp) / "still.png"
        subprocess.run(FFMPEG + ["-ss", f"{moment:.3f}", "-i", str(path), "-map", "0:v:0",
                                 "-frames:v", "1", str(target)])
        if not target.exists():
            return None
        with Image.open(target) as image:
            return image.convert("RGB")
