"""Upload a finished AI mix to YouTube and schedule it, the same way Protestant-Mezmur does.

Authorization uses the YOUTUBE_OAUTH_JSON secret (client_id, client_secret, refresh_token)
and checks it belongs to the YOUTUBE_CHANNEL_ID channel. The video uploads as private with
YouTube's own scheduler set to the next free daily slot, then gets its thumbnail.

Duplicate protection: every upload carries a tag naming its GitHub run. Before uploading,
the channel's recent uploads are checked for that tag, so a re-run never posts twice.

Usage: python -m scripts.youtube_upload OUTPUT_FOLDER
"""
import argparse
from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import re
import sys
import time

SCOPES = ["https://www.googleapis.com/auth/youtube.force-ssl"]
# 17:00 Ethiopia time (EAT, UTC+3) every day; set YOUTUBE_PUBLISH_HOURS_UTC to change, e.g. "14" or "6,14".
DEFAULT_HOURS_UTC = (14,)
MIN_LEAD = timedelta(minutes=15)
# How a purpose reads in a playlist name such as "Cinematic Music for {use}".
PLAYLIST_USE = {
    "Study": "Study", "Work / Focus": "Work", "Reading": "Reading", "Relaxation": "Relaxation",
    "Sleeping": "Sleep", "Meditation": "Meditation", "Gaming": "Gaming", "Walking": "Walking",
    "Running": "Running", "Workout": "Workouts", "General listening": "",
}


def playlist_for(template, purpose):
    """One playlist per purpose: "Cinematic Music for {use}" becomes "Cinematic Music for Study".

    General listening drops the "for …" part ("Cinematic Music").
    """
    if "{use}" not in template:
        return template
    use = PLAYLIST_USE.get(purpose, "")
    name = template.replace("{use}", use) if use else re.sub(r"\s*(for|-|·|\|)?\s*\{use\}", "", template)
    return " ".join(name.split())


class UploadError(RuntimeError):
    """A problem whose message is safe to show in public logs."""


def publish_hours():
    raw = os.environ.get("YOUTUBE_PUBLISH_HOURS_UTC", "").strip()
    if not raw:
        return DEFAULT_HOURS_UTC
    try:
        hours = tuple(sorted({int(part) for part in raw.split(",")}))
    except ValueError:
        raise UploadError("YOUTUBE_PUBLISH_HOURS_UTC must be hours such as 14 or 6,14") from None
    if not hours or any(not 0 <= hour <= 23 for hour in hours):
        raise UploadError("YOUTUBE_PUBLISH_HOURS_UTC must be hours between 0 and 23")
    return hours


def limit_title(value, limit=100):
    clean = re.sub(r"[\x00-\x1f\x7f<>]", " ", value)
    return " ".join(clean.split())[:limit].rstrip()


def limit_description(value, limit=5000):
    clean = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f<>]", " ", value).strip()
    return clean.encode("utf-8")[:limit].decode("utf-8", errors="ignore").rstrip()


def limit_tags(values, limit=500):
    """YouTube counts separators and the quotes around tags with spaces."""
    result, cost, seen = [], 0, set()
    for value in values:
        tag = " ".join(re.sub(r'[<>,"\x00-\x1f\x7f]', " ", value).split())
        extra = len(tag) + (2 if " " in tag else 0) + (1 if result else 0)
        if not tag or tag.casefold() in seen or cost + extra > limit:
            continue
        result.append(tag)
        cost += extra
        seen.add(tag.casefold())
    return result


def marker_for(run_id):
    return f"soundtrack-run-{run_id}"


def next_slot(taken, now, hours):
    """The first daily slot at least 15 minutes away that no scheduled video already uses."""
    earliest = now + MIN_LEAD
    day = earliest.replace(hour=0, minute=0, second=0, microsecond=0)
    for _ in range(400):
        for hour in hours:
            slot = day.replace(hour=hour)
            if slot >= earliest and slot not in taken:
                return slot
        day += timedelta(days=1)
    raise UploadError("No free publication slot in the next year")


def load_kit(folder):
    folder = Path(folder)
    video, thumbnail = folder / "original-music.mp4", folder / "thumbnail.jpg"
    for path in (video, thumbnail, folder / "youtube-title.txt", folder / "youtube-description.txt"):
        if not path.is_file():
            raise UploadError(f"Missing {path.name}; upload only a complete finished mix")
    manifest_file = folder / "manifest.json"
    purpose = json.loads(manifest_file.read_text(encoding="utf-8")).get("purpose", "") if manifest_file.exists() else ""
    tags_file = folder / "youtube-tags.txt"
    tags = [tag.strip() for tag in tags_file.read_text(encoding="utf-8").split(",")] if tags_file.exists() else []
    return {
        "folder": folder, "video": video, "thumbnail": thumbnail,
        "title": limit_title((folder / "youtube-title.txt").read_text(encoding="utf-8").strip()),
        "description": limit_description((folder / "youtube-description.txt").read_text(encoding="utf-8")),
        "tags": tags, "purpose": purpose,
    }


def youtube_client():
    logging.getLogger("googleapiclient.http").disabled = True  # Retry warnings can include session URLs.
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    try:
        info = json.loads(os.environ["YOUTUBE_OAUTH_JSON"])
        values = {name: info[name] for name in ("refresh_token", "client_id", "client_secret")}
        if not all(isinstance(value, str) and value.strip() for value in values.values()):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise UploadError("Set the YOUTUBE_OAUTH_JSON secret to {client_id, client_secret, refresh_token}") from None
    credentials = Credentials(token=None, token_uri="https://oauth2.googleapis.com/token", scopes=SCOPES, **values)
    try:
        credentials.refresh(Request())
    except Exception:
        raise UploadError("Google refused the YOUTUBE_OAUTH_JSON login; create a new refresh token") from None
    return build("youtube", "v3", credentials=credentials, cache_discovery=False)


def channel_uploads(service, channel):
    """Check the login is for `channel`, and return its most recent uploads with tags and schedules."""
    if not re.fullmatch(r"UC[A-Za-z0-9_-]{22}", channel or ""):
        raise UploadError("YOUTUBE_CHANNEL_ID must be the channel's UC... ID, not its name or @handle")
    items = service.channels().list(part="id,snippet,contentDetails", mine=True).execute(num_retries=3).get("items", [])
    if [item["id"] for item in items] != [channel]:
        found = ", ".join(f"\"{item.get('snippet', {}).get('title', '?')}\" ({item['id']})" for item in items) or "no channel"
        raise UploadError(f"The YouTube login is for {found}, but YOUTUBE_CHANNEL_ID is {channel}. "
                          "Authorize the house-music channel in OAuth Playground, or fix the variable")
    playlist = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    entries = service.playlistItems().list(part="contentDetails", playlistId=playlist,
                                           maxResults=50).execute(num_retries=3).get("items", [])
    ids = [entry["contentDetails"]["videoId"] for entry in entries]
    if not ids:
        return []
    return service.videos().list(part="snippet,status", id=",".join(ids)).execute(num_retries=3).get("items", [])


def upload(kit, service, channel, run_id, now=None, hours=None, playlist_name=""):
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    marker = marker_for(run_id)
    recent = channel_uploads(service, channel)
    for video in recent:
        if marker in (video.get("snippet", {}).get("tags") or []):
            print(f"Already uploaded by this run: https://youtu.be/{video['id']}", flush=True)
            # A re-run still finishes what the first one missed, such as the playlist.
            return {"status": "already_uploaded", "video_id": video["id"], "url": f"https://youtu.be/{video['id']}",
                    "playlist": _playlist(service, video["id"], playlist_name)}
    taken = set()
    for video in recent:
        when = video.get("status", {}).get("publishAt")
        if when:
            taken.add(datetime.fromisoformat(when.replace("Z", "+00:00")).astimezone(timezone.utc)
                      .replace(minute=0, second=0, microsecond=0))
    slot = next_slot(taken, now, hours or publish_hours())
    from googleapiclient.http import MediaFileUpload

    body = {
        "snippet": {"title": kit["title"], "description": kit["description"],
                    "tags": limit_tags([marker] + kit["tags"]), "categoryId": "10",
                    "defaultLanguage": "en"},
        "status": {"privacyStatus": "private", "publishAt": slot.strftime("%Y-%m-%dT%H:%M:%SZ"),
                   "selfDeclaredMadeForKids": False},
    }
    media = MediaFileUpload(str(kit["video"]), mimetype="video/mp4", chunksize=16 * 1024 * 1024, resumable=True)
    request = service.videos().insert(part="snippet,status", body=body, notifySubscribers=True, media_body=media)
    response = None
    while response is None:
        progress, response = request.next_chunk(num_retries=3)
        if progress:
            print(f"Uploading: {progress.progress():.0%}", flush=True)
    video_id = response.get("id", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        raise UploadError("YouTube returned no video ID; check YouTube Studio before running again")
    url = f"https://youtu.be/{video_id}"
    print(f"YouTube accepted the video: {url}", flush=True)
    receipt = {"status": "scheduled", "video_id": video_id, "url": url, "title": kit["title"],
               "publish_at": body["status"]["publishAt"], "run_id": run_id, "thumbnail": False}
    try:
        service.thumbnails().set(videoId=video_id, media_body=MediaFileUpload(
            str(kit["thumbnail"]), mimetype="image/jpeg")).execute(num_retries=3)
        receipt["thumbnail"] = True
    except Exception as error:  # The video is scheduled either way; the thumbnail can be set in Studio.
        print(f"::warning::The thumbnail could not be set ({type(error).__name__}); set it in YouTube Studio.")
    receipt["playlist"] = _playlist(service, video_id, playlist_name)
    return receipt


def _playlist(service, video_id, name):
    """Add to the playlist; a failure only warns, because the video itself is safe."""
    if not name:
        return None
    try:
        add_to_playlist(service, video_id, name)
        return name
    except Exception as error:
        message = str(error) if isinstance(error, UploadError) else f"Could not add the video to {name!r} ({_reason(error)})"
        print(f"::warning::{message}. Add it in YouTube Studio, or run this upload again.", flush=True)
        return None


def _reason(error):
    """YouTube's short error reason (e.g. playlistNotFound), which is safe to log."""
    try:
        return json.loads(error.content)["error"]["errors"][0]["reason"]
    except Exception:
        return type(error).__name__


def add_to_playlist(service, video_id, name, wait=None):
    """Make sure the video is in the channel's playlist called `name`, creating it if needed.

    A playlist made seconds earlier can refuse new items for a moment, so adding retries.
    """
    wait = wait or time.sleep
    playlist, token = None, None
    while playlist is None:
        page = service.playlists().list(part="id,snippet", mine=True, maxResults=50,
                                        pageToken=token).execute(num_retries=3)
        playlist = next((item["id"] for item in page.get("items", [])
                         if item["snippet"]["title"].strip().casefold() == name.casefold()), None)
        token = page.get("nextPageToken")
        if not token:
            break
    if playlist is None:
        created = service.playlists().insert(part="snippet,status", body={
            "snippet": {"title": name, "description": f"{name}: a new one-hour mix every day."},
            "status": {"privacyStatus": "public"}}).execute(num_retries=3)
        playlist = created["id"]
        print(f"Created the playlist {name!r}.", flush=True)
        wait(10)
    else:
        present = service.playlistItems().list(part="id", playlistId=playlist, videoId=video_id,
                                               maxResults=1).execute(num_retries=3).get("items", [])
        if present:
            return playlist
    for attempt in range(4):
        try:
            service.playlistItems().insert(part="snippet", body={"snippet": {
                "playlistId": playlist, "resourceId": {"kind": "youtube#video", "videoId": video_id}}}).execute()
            return playlist
        except Exception as error:
            if attempt == 3:
                raise UploadError(f"YouTube would not add the video to {name!r} ({_reason(error)})") from None
            wait(10 * (attempt + 1))


def summary(receipt):
    if receipt["status"] == "already_uploaded":
        return (f"### YouTube\n\nAlready uploaded by this run: {receipt['url']}\n"
                f"- **Playlist:** {receipt.get('playlist') or 'none'}\n")
    when = datetime.fromisoformat(receipt["publish_at"].replace("Z", "+00:00"))
    eat = when.astimezone(timezone(timedelta(hours=3)))
    return (f"### YouTube\n\n- **Video:** {receipt['url']}\n- **Title:** {receipt['title']}\n"
            f"- **Goes public:** {eat:%A %d %B %Y, %H:%M} Ethiopia time ({receipt['publish_at']})\n"
            f"- **Thumbnail:** {'set' if receipt['thumbnail'] else 'not set — add it in Studio'}\n"
            f"- **Playlist:** {receipt.get('playlist') or 'none'}\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--dry-run", action="store_true", help="Check the files only; no login or upload")
    parser.add_argument("--run-id", default=os.environ.get("GITHUB_RUN_ID", "local"),
                        help="The run that made the video; a video is never uploaded twice for one run")
    args = parser.parse_args(argv)
    try:
        kit = load_kit(args.folder)
        if args.dry_run:
            print(f"Ready to upload {kit['video'].name}: {kit['title']}")
            return 0
        if not re.fullmatch(r"[0-9]+|local", args.run_id):
            raise UploadError("The run ID must be a number")
        receipt = upload(kit, youtube_client(), os.environ.get("YOUTUBE_CHANNEL_ID", "").strip(), args.run_id,
                         playlist_name=playlist_for(" ".join(os.environ.get("YOUTUBE_PLAYLIST", "").split()),
                                                    kit["purpose"])[:150])
    except UploadError as error:
        print(f"::error::{error}")
        return 1
    (args.folder / "youtube-upload.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    text = summary(receipt)
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as handle:
            handle.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
