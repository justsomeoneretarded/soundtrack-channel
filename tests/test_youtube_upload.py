"""The YouTube uploader with a fake API: slot choice, duplicate protection and the request it sends."""
from datetime import datetime, timezone
import json

import pytest

from scripts import youtube_upload as yt

CHANNEL = "UC" + "a" * 22


class Call:
    def __init__(self, result):
        self.result = result

    def execute(self, num_retries=0):
        return self.result


class FakeInsert:
    count = 0

    def next_chunk(self, num_retries=0):
        FakeInsert.count += 1
        return None, {"id": "abcdefghijk" if FakeInsert.count == 1 else f"video{FakeInsert.count:06d}"}


class FakeYouTube:
    def __init__(self, videos=(), channel=CHANNEL):
        self.videos_on_channel, self.channel, self.inserted, self.thumbnail = list(videos), channel, None, None
        self.playlists_on_channel, self.playlist_items, self.refuse_inserts = [], [], 0

    def channels(self):
        fake = self

        class Channels:
            def list(self, **_):
                return Call({"items": [{"id": fake.channel, "contentDetails": {"relatedPlaylists": {"uploads": "UU"}}}]})
        return Channels()

    def videos(self):
        fake = self

        class Videos:
            def list(self, **_):
                return Call({"items": fake.videos_on_channel})

            def insert(self, part, body, notifySubscribers, media_body):
                fake.inserted = body
                return FakeInsert()
        return Videos()

    def playlists(self):
        fake = self

        class Playlists:
            def list(self, **_):
                return Call({"items": fake.playlists_on_channel})

            def insert(self, part, body):
                fake.playlists_on_channel.append({"id": "PLnew", "snippet": body["snippet"]})
                return Call({"id": "PLnew"})
        return Playlists()

    def playlistItems(self):
        fake = self

        class Items:
            def list(self, playlistId=None, videoId=None, **_):
                if videoId:
                    return Call({"items": [{"id": "x"} for item in fake.playlist_items
                                           if item["resourceId"]["videoId"] == videoId and item["playlistId"] == playlistId]})
                return Call({"items": [{"contentDetails": {"videoId": v["id"]}} for v in fake.videos_on_channel]})

            def insert(self, part, body):
                if fake.refuse_inserts:
                    fake.refuse_inserts -= 1
                    raise RuntimeError("not ready")
                fake.playlist_items.append(body["snippet"])
                return Call({})
        return Items()

    def thumbnails(self):
        fake = self

        class Thumbnails:
            def set(self, videoId, media_body):
                fake.thumbnail = videoId
                return Call({})
        return Thumbnails()


@pytest.fixture(autouse=True)
def fresh_ids(monkeypatch):
    FakeInsert.count = 0
    monkeypatch.setattr(yt.time, "sleep", lambda seconds: None)


@pytest.fixture
def kit(tmp_path):
    (tmp_path / "original-music.mp4").write_bytes(b"\0" * 1024)
    (tmp_path / "thumbnail.jpg").write_bytes(b"\xff\xd8\xff" + b"\0" * 100)
    (tmp_path / "youtube-title.txt").write_text("Deep Focus | 1 Hour of Original House Music\n")
    (tmp_path / "youtube-description.txt").write_text("An hour of house.\n\n#HouseMusic\n")
    (tmp_path / "youtube-tags.txt").write_text("deep house, focus music, ai music\n")
    return yt.load_kit(tmp_path)


NOON = datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc)


def test_next_slot_skips_taken_days_and_needs_lead_time():
    hours = (14,)
    assert yt.next_slot(set(), NOON, hours) == datetime(2026, 12, 15, 14, tzinfo=timezone.utc)
    late = datetime(2026, 12, 15, 13, 50, tzinfo=timezone.utc)
    assert yt.next_slot(set(), late, hours) == datetime(2026, 12, 16, 14, tzinfo=timezone.utc)
    taken = {datetime(2026, 12, 15, 14, tzinfo=timezone.utc)}
    assert yt.next_slot(taken, NOON, hours) == datetime(2026, 12, 16, 14, tzinfo=timezone.utc)


def test_upload_schedules_privately_with_marker_and_thumbnail(kit):
    service = FakeYouTube(videos=[{"id": "zzzzzzzzzzz", "snippet": {"tags": []},
                                   "status": {"publishAt": "2026-12-15T14:00:00Z"}}])
    receipt = yt.upload(kit, service, CHANNEL, "123", now=NOON, hours=(14,))
    status = service.inserted["status"]
    assert status["privacyStatus"] == "private" and status["publishAt"] == "2026-12-16T14:00:00Z"
    assert service.inserted["snippet"]["tags"][0] == "soundtrack-run-123"
    assert service.inserted["snippet"]["categoryId"] == "10"
    assert receipt["url"] == "https://youtu.be/abcdefghijk" and receipt["thumbnail"]
    assert "Ethiopia time" in yt.summary(receipt) and "17:00" in yt.summary(receipt)


def test_rerun_never_uploads_twice(kit):
    service = FakeYouTube(videos=[{"id": "existing123", "snippet": {"tags": ["soundtrack-run-123"]}, "status": {}}])
    receipt = yt.upload(kit, service, CHANNEL, "123", now=NOON, hours=(14,))
    assert receipt["status"] == "already_uploaded" and service.inserted is None


def test_wrong_channel_and_bad_settings_are_refused(kit, monkeypatch):
    with pytest.raises(yt.UploadError, match="but YOUTUBE_CHANNEL_ID is"):
        yt.upload(kit, FakeYouTube(channel="UC" + "b" * 22), CHANNEL, "1", now=NOON)
    with pytest.raises(yt.UploadError, match="UC"):
        yt.upload(kit, FakeYouTube(), "@myhandle", "1", now=NOON)
    monkeypatch.setenv("YOUTUBE_PUBLISH_HOURS_UTC", "25")
    with pytest.raises(yt.UploadError):
        yt.publish_hours()


def test_metadata_fits_youtube_limits(tmp_path, kit):
    tags = yt.limit_tags([f"tag number {index}" for index in range(100)])
    assert sum(len(tag) + 2 for tag in tags) + len(tags) - 1 <= 500
    assert len(yt.limit_title("x" * 300)) == 100
    assert len(yt.limit_description("é" * 4000).encode()) <= 5000
    assert yt.main([str(kit["folder"]), "--dry-run"]) == 0
    missing = tmp_path / "empty"
    missing.mkdir()
    assert yt.main([str(missing), "--dry-run"]) == 1
    assert not (kit["folder"] / "youtube-upload.json").exists()
    json.dumps(yt.summary({"status": "already_uploaded", "url": "u"}))


def test_playlist_is_found_or_created(kit):
    service = FakeYouTube()
    receipt = yt.upload(kit, service, CHANNEL, "7", now=NOON, hours=(14,), playlist_name="Deep Focus House Mixes")
    assert receipt["playlist"] == "Deep Focus House Mixes"
    assert service.playlist_items[0]["playlistId"] == "PLnew"
    service.inserted = None
    service.videos_on_channel = []
    yt.upload(kit, service, CHANNEL, "8", now=NOON, hours=(14,), playlist_name="deep focus house mixes")
    assert len(service.playlists_on_channel) == 1 and len(service.playlist_items) == 2  # Reused, not duplicated.


def test_playlist_add_retries_and_reruns_complete_it(kit, monkeypatch):
    monkeypatch.setattr(yt.time, "sleep", lambda seconds: None)
    service = FakeYouTube()
    service.refuse_inserts = 2  # A brand-new playlist refuses items for a moment.
    receipt = yt.upload(kit, service, CHANNEL, "9", now=NOON, hours=(14,), playlist_name="Deep Focus House Mixes")
    assert receipt["playlist"] == "Deep Focus House Mixes" and len(service.playlist_items) == 1
    # A re-run of an uploaded video adds it to the playlist only if it is missing.
    service.videos_on_channel = [{"id": "abcdefghijk", "snippet": {"tags": ["soundtrack-run-9"]}, "status": {}}]
    again = yt.upload(kit, service, CHANNEL, "9", now=NOON, hours=(14,), playlist_name="Deep Focus House Mixes")
    assert again["status"] == "already_uploaded" and len(service.playlist_items) == 1


def test_each_purpose_gets_its_own_playlist():
    template = "Cinematic Music for {use}"
    assert yt.playlist_for(template, "Study") == "Cinematic Music for Study"
    assert yt.playlist_for(template, "Work / Focus") == "Cinematic Music for Work"
    assert yt.playlist_for(template, "Sleeping") == "Cinematic Music for Sleep"
    assert yt.playlist_for(template, "General listening") == "Cinematic Music"
    assert yt.playlist_for("Deep Focus House Mixes", "Study") == "Deep Focus House Mixes"
