# Original AI music workflow

This is a manual workflow for a five-minute preview or a 60-minute cinematic instrumental mix. The taste input is an optional mood and instrumentation prompt. The title appears on the artwork and in the upload text.

## Runner setup

1. Install [ACE-Step 1.5](https://github.com/ace-step/ACE-Step-1.5) on a Linux machine with a supported GPU and start its API on loopback port 8001. From an ACE-Step checkout with its documented dependencies installed, run `uv run acestep-api --host 127.0.0.1 --port 8001`. Verify with `curl --fail http://127.0.0.1:8001/health`.
2. Register that machine as a GitHub Actions self-hosted runner with the custom label `ace-step`. Install FFmpeg, FFprobe, and DejaVu Sans fonts on the runner. If the API requires authentication, configure an `ACESTEP_API_KEY` repository secret matching the server.
3. In **Actions → Render original AI music → Run workflow**, enter a title. Use the default five-minute preview to judge the cues and transitions before making an hour. Download the `original-ai-music` artifact.

The workflow generates three cues for a preview or 16 cues for a full mix. It uses AI-generated audio and the soundtrack workflow’s film imagery and exports an MP4, thumbnail, YouTube title, and YouTube description. It sends the mood brief to the local model along with cue-specific form, harmony, rhythmic changes, and orchestration instructions. Use a descriptive mood and instrumentation rather than asking it to copy a film score. Check the license of the checkpoint you install for your intended use.

The script can also run locally from the repository root with the ACE-Step server available and the repository requirements installed. Pass local footage with `--clips` to render from files.

```bash
mkdir -p ai-history
python -m scripts.ai_music --history ai-history --title "City After Midnight" \
  --mood "restrained noir jazz, brushed drums, electric piano, warm bass" \
  --minutes 5 --out ai-output
```

## GitHub-hosted CPU test

Select **30 seconds (GitHub CPU)** to generate a short instrumental cue on the standard Ubuntu runner. This experimental mode installs the CPU build of PyTorch and runs ACE-Step locally on the runner without a GPU, account secret, or music API subscription. Find the result in the `original-ai-music-cpu-preview` artifact. The numeric five-minute and 60-minute options use the GPU runner described above.


## Keep each generation fresh

GitHub Actions uses the `ai-cue-history` branch as a durable registry of decoded-audio SHA-256 fingerprints and generation seeds. Keep that branch even after artifacts expire. Both preview and playlist jobs read the same history, generate fresh seeds, reject exact decoded-audio matches, and push new records before uploading an artifact. If a concurrent job changes the history first, the second push fails and the job uploads nothing. For local runs, reuse the same `--history` directory to keep a separate local history.

Long mixes play freshly generated cues in sequence with crossfades. If there is insufficient fresh audio to fill the requested duration, the run fails before rendering. The registry starts when this feature is enabled. Older exports have no recorded cue fingerprints, and exact fingerprint checks cannot guarantee that two independently generated cues will sound different.


## One hour on GitHub-hosted CPUs

Select **60 minutes (GitHub CPU)** to generate 16 four-minute cues across standard Ubuntu jobs, with up to eight jobs running at once. The final job downloads the cue batches, verifies their fingerprints against each other and the most recent registry snapshot, then renders and publishes exactly one hour. The final artifact is named `original-ai-music-cpu-playlist`.

If a batch job fails, rerun the failed jobs while the successful cue artifacts are still available. The final render starts only after every cue job succeeds, and fails before publishing if the fresh cues are too short or a duplicate is detected. Cue artifacts expire after three days. This mode benchmarks longer CPU generation and can take substantially longer than the short preview.

## Arrangement, visuals, and chapters

The playlist orders cues along a quiet-to-full-to-quiet intensity curve, with a reflective dip midway. It uses estimated pulse and pitch-class content to favor compatible joins, shortens sustained near-silence within cues, and crossfades without reusing audio. The MP4 uses the soundtrack workflow’s graded scene reel, dissolves, and on-screen titles. Thumbnail options use TMDB stills when configured or frames from the source footage. The description credits the visual sources. Film imagery can still receive copyright claims. Multi-cue exports include embedded chapters and matching YouTube timestamps.

To revise a published hosted playlist while its batches remain available, select **60 minutes (GitHub CPU)**, enter its completed run ID as **recovery_run**, and enable **remaster**. This requires an exact match to one registered cue batch and creates a new edit of that playlist. Regular generation runs still reject previously published cues.

Select **5 minutes (GitHub CPU)** to generate an opening, rhythmic middle, and closing cue in three parallel jobs. The final job uses the same arrangement, duplicate check, film reel, thumbnail options, and chapters as the hosted hour.

Select **70 minutes (GitHub CPU)** for a longer mix from 19 fresh four-minute cues. AI exports target **−11 LUFS** with peak limiting. The achieved loudness can be lower when the mix has large peaks. The soundtrack workflow retains its own loudness setting.

## Listening purpose and visual workflows

All three AI workflows offer a **Purpose** dropdown. Study, Work / Focus, Walking, Sleeping, Running, Workout, Relaxation, Meditation, Reading, Gaming, and General listening provide different music directions. They guide the model's rhythm, dynamics, and arrangement. Treat BPM ranges as prompt targets.

- **Render original AI music** defaults to a film-scene reel and also offers real still images.
- The **stills** setting in **Render original AI music** keeps the soundtrack-style thumbnail layout and searches TMDB for official stills when available. A custom photo query searches Wikimedia Commons instead. The slideshow uses photos, and its upload description credits the sources.
- **Render Ethiopian-inspired AI music** starts with a tizita-inspired Ethio-jazz brief and Ethiopian photography. It uses the same thumbnail typography with a real photo and a purpose-specific headline such as **ETHIO-JAZZ STUDY**. Thumbnails use place and coffee images from that collection, without portrait-led artwork.

- **Render house music with motivational text** uses original instrumental house and text cards on a plain background. It generates ten short focus headlines over real character stills from the selected **thumbnail_movie**. The stills are sourced through TMDB and appear only in thumbnails. The video itself contains text on a plain background.

The still-photo mode does not extract frames from video. Wikimedia Commons photos are filtered for reusable licenses and credited in the export. The playlist cue history is shared by all three workflows.

## Minimal inputs and quality checks

For movie mixes, enter the title. For Ethiopian and text-only house mixes, you can run with the supplied defaults. Purpose, mood and the thumbnail movie are optional ways to steer the result. The default hosted mix is five minutes.

AI exports include `audio-quality.json` with final measured loudness and true peak, quiet gaps, cue transitions and pulse coverage. The workflow limits excessive encoded peaks before upload. Quiet-purpose presets lower the loudness target. Rhythmic presets set an explicit tempo target and use an onset-matched crossfade when the adjacent cues support one. Tempo and continuity warnings are reported for review.

Cue history checks normalized spectral patterns for very close matches in addition to exact PCM fingerprints and seeds. Publication retries concurrent Git conflicts and rechecks the current registry before uploading. New hosted cue batches carry their brief, and incomplete batches created before brief tracking cannot be resumed as fresh generations. Previously published batches can still be remastered when their complete fingerprints match the registry.

Long text videos use 36 focus messages with more time to read each one. Ethiopian videos rotate the order of the seven reviewed photographs after each pass.
