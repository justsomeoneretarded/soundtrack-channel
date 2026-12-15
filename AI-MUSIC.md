# Original AI music workflows

Three workflows make original instrumental mixes with [ACE-Step 1.5](https://github.com/ace-step/ACE-Step-1.5), an open-source music model, and package each one for YouTube:

| Workflow | Music | Picture |
| --- | --- | --- |
| **Render original AI music** | Cinematic instrumental, or your own mood | A slowly moving slideshow of real photos (default), or a film-scene reel |
| **Render Ethiopian-inspired AI music** | Ethio-jazz across the four qenet (Tizita, Bati, Ambassel, Anchihoye) | Ethiopian photography with slow pans, zooms and dissolves |
| **Render house music with motivational text** | Instrumental deep house, shaped like a DJ set | Big motivational messages over a drifting colour field |

Every run produces:

| File | Purpose |
| --- | --- |
| `original-music.mp4` | 1280×720 video at YouTube's −14 LUFS reference, with chapters |
| `short.mp4` | 45-second vertical Short from the most intense stretch (5-minute and longer mixes) |
| `thumbnail.jpg` … `thumbnail-10.jpg` | Ten thumbnail options |
| `youtube-title.txt`, `youtube-title-options.txt` | Five titles in different shapes, all under 100 characters |
| `youtube-description.txt` | A readable description with chapters, the instruments, keys and tempo, and photo credits |
| `youtube-tags.txt` | Tags within YouTube's limit |
| `audio-quality.json` | Loudness, true peak, joins, beat, and a variety report for every cue |
| `manifest.json` | Everything above, plus each cue's plan |

## Run it

Open **Actions**, pick a workflow, enter a title, and run. Start with **30 seconds** or **5 minutes** to hear the sound, then make **60** or **70 minutes**. Vary the title between uploads: the title also seeds the thumbnails and photo order.

| Input | Effect |
| --- | --- |
| `purpose` | Study, Work / Focus, Sleeping, Workout… Sets how much the music may change, its energy range and tempo |
| `mood` | Optional plain words such as "rainy night, felt piano, cello". Added to every cue's description |
| `length` | 30 seconds, 5, 60 or 70 minutes |
| `runner` | **GitHub CPU (free)**, or **Self-hosted GPU** (see below) |
| `visual_mode` | `stills` (default) or `footage` (film scenes from YouTube; see the README's notes on sign-in and rights) |
| `image_query` | Optional photo search for `stills`, such as "Tokyo street at night" |
| `thumbnail_movie` | House workflow only. Blank makes original artwork; a movie name uses its TMDB stills instead |

## How each cue is written

ACE-Step reads two texts: a **caption** for the overall sound and a **lyrics** field that works as a script for how the music unfolds. The workflows write both for every cue (`scripts/ai_plan.py`):

- **Caption**: the genre, the cue's lead and supporting instruments, the energy at this point in the hour, and the listening purpose, in plain words. Music-theory jargon is left out because the model follows plain descriptions much better.
- **Section outline** in the lyrics field, for example `[Intro - felt piano alone]`, `[Theme - adding solo cello]`, `[Bridge - melody on solo cello]`, `[Outro - felt piano, fade out]`. Instrumental cues send only these tags.
- **Key**: the hour moves between related keys (neighbours on the circle of fifths and relative major/minor), then returns home for the last cue.
- **Tempo**: follows the hour's energy within the purpose's range. Walking, Running and Workout stay inside their BPM range.
- **Time signature**: 6/8 for Ethio-jazz (4/4 for walking, running and workouts), 4/4 for house, occasional 3/4 for reading and relaxation.
- **Lead instrument**: rotates cue by cue, and no lead-and-partner pairing repeats within a video.

The purpose sets a complexity budget. Sleep and meditation cues have three gentle sections and no drums; study and focus cues stay steady with four sections; general listening and gaming get a full arc with a climax. Every purpose still changes across the hour.

On a GPU server, ACE-Step's planning language model can also lay out each cue (its "thinking" mode). The GPU job turns it on; set the repository variable `ACESTEP_THINKING` to `false` to turn it off. The CPU runners cannot load it.

## Quality checks

Each cue is checked as soon as it is generated:

- **Duplicates**: exact decoded-audio fingerprints, seeds, and close spectral matches against every cue ever published by this repository.
- **Beat**: for rhythmic purposes, whether the measured pulse matches the requested tempo.
- **Variety**: how often the harmony changes, whether the cue repeats one short pattern exactly (a stuck loop), and the longest stretch where nothing moves. Sleep and meditation music is meant to be still, so it is reported but never rejected.

A cue that fails the beat or variety check is generated once more, if the job has time left, and the better of the two is kept. A failed generation is retried once with a new seed.

The finished mix follows the cue plan's order (its energy arc and key path), joins cues with crossfades (beat-matched for rhythmic purposes), and is mastered with a single gain to YouTube's −14 LUFS reference, or quieter for sleep, meditation, reading and relaxation. A limiter running at four times the sample rate catches peaks between samples, and audio is encoded at 384 kbps (YouTube's recommended stereo rate) because FFmpeg's AAC encoder at 192 kbps pushed bass-heavy mixes several dB past the limiter. The encoded file is only turned down if it would clip. `audio-quality.json` lists every cue's key, tempo, lead and variety, the hour's spread of keys and instruments, and any warnings.

## Keep each generation fresh

The `ai-cue-history` branch records every published cue. The publish job creates it on first use; keep it after artifacts expire. Jobs that generate or render music only read it. The final **publish** job is the only one that can write to the repository: it records the new cues, retrying if another run published at the same moment, and only then releases the artifact. If a cue was published by another run in the meantime, nothing is released.

## GitHub CPU runs

The free option runs ACE-Step's CPU build on standard Ubuntu runners. Each cue of a 60- or 70-minute mix is generated in its own job, all at once (public repositories can run 20 jobs at a time), and a final job assembles the mix. CPU generation is slow: a full hour can take several hours. Python packages are cached between runs; the model weights (about 10 GB) are larger than GitHub's cache allows and download in each job.

If a cue job fails, re-run the failed jobs while the other cue artifacts are available (three days), or start a new run with that run's ID as **recovery_run**. Use the same title, mood, purpose and length. To re-render a published mix from the same cues, enter its run ID as **recovery_run** and enable **remaster**.

## Self-hosted GPU

1. On a Linux machine with a supported GPU, install ACE-Step 1.5 and start its API on port 8001: from an ACE-Step checkout, `uv run acestep-api --host 127.0.0.1 --port 8001`. Check it with `curl --fail http://127.0.0.1:8001/health`.
2. Register the machine as a self-hosted runner with the label `ace-step`, and install FFmpeg and DejaVu fonts on it. If the API needs a key, add it as the `ACESTEP_API_KEY` secret.
3. Set the repository variable `ACESTEP_GPU_RUNNER` to `true`. Until then the workflows refuse the GPU option instead of waiting for a runner that does not exist.

Check the license of the checkpoint you install for your intended use.

## Run locally

With an ACE-Step server running (set `ACESTEP_SERVER` if it is not on `127.0.0.1:8001`):

```bash
mkdir -p ai-history
python -m scripts.ai_music --history ai-history --title "City After Midnight" \
  --mood "rainy night, felt piano, cello" --purpose Study --minutes 5 --out ai-output
```

`--preview` makes the 30-second version. Pass `--clips` with `--visual-mode footage` to use your own video files. The tests run the whole pipeline against a fake ACE-Step server, so no GPU is needed: `python -m pytest tests/test_ai_music.py`.

## Visual sources

- **Ethiopian**: seven reviewed photographs in `scripts/assets/ethiopian`, plus up to 20 freely licensed landscape photos found on Wikimedia Commons for each run (coffee ceremony, Lalibela, Simien Mountains, Gondar, Lake Tana and more). Maps, flags, scans, blurry or flat images are skipped, and every photo is credited. The thumbnails use only the reviewed photos.
- **Stills**: TMDB stills are used only when TMDB finds the exact work named in the title; otherwise the title (or `image_query`) is searched on Wikimedia Commons.
- **Cinematic stills**: thumbnails use the house style over the mix's own photos: a huge purpose headline (the last word or line in gold) and "Cinematic music · for studying" small at the bottom. Titles lead with "City After Midnight — Cinematic Music to Study (1 Hour)".
- **House**: thumbnails are original artwork: a colour field with faint rings or waves, a headline for the purpose as large as the frame allows (the last word or line in gold), and "House music · for deep focus" small at the bottom. The video shows up to 60 motivational messages in heavy capitals that run edge to edge, about one a minute, following the hour from "Start now" to "Finish what you started". Workout, running and walking mixes use a training set instead.

Film stills and footage can still receive copyright claims. Photos from Commons are reusable under their licenses when credited, which the description does.

## Automatic YouTube uploads

**Daily house mix to YouTube** runs every morning at 08:23 Ethiopia time. It makes a 60-minute house mix with the next title from its list, uploads it as **private**, and uses YouTube's own scheduler to make it **public at 17:00 Ethiopia time**. If a run finishes too late for that day's slot, or the slot is already taken, the video takes the next free day. This works the same way as the Protestant-Mezmur uploader.

**Daily cinematic mix to YouTube** runs every day at 10:47 Ethiopia time on the cinematic channel. It takes the next title, mood and purpose from its list, and the video goes public at **18:00 Ethiopia time** in that purpose's playlist ("Cinematic Music for Study", "Cinematic Music for Work", "Cinematic Music for Sleep" and so on; general listening goes into "Cinematic Music").

Each kind of music has its own channel and its own settings. A missing setting stops the upload; it never falls back to another channel.

| Music | Secret | Variable | Release (UTC hours, optional variable) |
| --- | --- | --- | --- |
| House | `YOUTUBE_OAUTH_JSON` | `YOUTUBE_CHANNEL_ID` | `YOUTUBE_PUBLISH_HOURS_UTC`, default `14` (17:00 EAT) |
| Cinematic | `YOUTUBE_OAUTH_JSON_CINEMATIC` | `YOUTUBE_CHANNEL_ID_CINEMATIC` | `YOUTUBE_PUBLISH_HOURS_UTC_CINEMATIC`, default `15` (18:00 EAT) |
| Ethiopian | `YOUTUBE_OAUTH_JSON_ETHIOPIAN` | `YOUTUBE_CHANNEL_ID_ETHIOPIAN` | `YOUTUBE_PUBLISH_HOURS_UTC_ETHIOPIAN`, default `14` |

One-time setup for each channel:

| Where | Name | Value |
| --- | --- | --- |
| Settings → Secrets and variables → Actions → **Secrets** | `YOUTUBE_OAUTH_JSON` | `{"client_id": "…", "client_secret": "…", "refresh_token": "…"}` for the house-music channel, made in Google's OAuth Playground with the scope `https://www.googleapis.com/auth/youtube.force-ssl` |
| Settings → Secrets and variables → Actions → **Variables** | `YOUTUBE_CHANNEL_ID` | The channel's `UC…` ID |
| Variables (optional) | `YOUTUBE_PUBLISH_HOURS_UTC` | Release hours in UTC, e.g. `14` (17:00 EAT, the default) or `6,14` |

- **Manual runs:** **Render house music with motivational text** has an **upload_youtube** box, ticked by default. Untick it to only make the video.
- **Upload an earlier run:** **Publish an AI mix to YouTube** takes a finished run's ID and the channel, and uploads that video without rendering again.
- **No duplicates:** every upload is tagged with the run that made it, and the uploader checks the channel for that tag first, so re-running never posts twice.
- **Thumbnails:** the first thumbnail is set automatically. YouTube allows custom thumbnails only on channels that have verified a phone number; without that, the video still uploads and the run shows a warning.
- **Checking a run:** each upload run's summary shows the video link and when it goes public, and keeps a `youtube-upload.json` receipt.
- **Stopping the schedule:** to pause the daily run, open **Actions → Daily house mix to YouTube → ⋯ → Disable workflow**. GitHub also pauses scheduled workflows after 60 days without any repository activity.
