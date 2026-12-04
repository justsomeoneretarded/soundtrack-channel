# Original AI music workflow

This is a manual workflow for a five-minute preview or a 60-minute cinematic instrumental mix. The taste input is an optional mood and instrumentation prompt. The title appears on the artwork and in the upload text.

## Runner setup

1. Install [ACE-Step 1.5](https://github.com/ace-step/ACE-Step-1.5) on a Linux machine with a supported GPU and start its API on loopback port 8001. From an ACE-Step checkout with its documented dependencies installed, run `uv run acestep-api --host 127.0.0.1 --port 8001`. Verify with `curl --fail http://127.0.0.1:8001/health`.
2. Register that machine as a GitHub Actions self-hosted runner with the custom label `ace-step`. Install FFmpeg, FFprobe, and DejaVu Sans fonts on the runner. If the API requires authentication, configure an `ACESTEP_API_KEY` repository secret matching the server.
3. In **Actions → Render original AI music → Run workflow**, enter a title. Use the default five-minute preview to judge the cues and transitions before making an hour. Download the `original-ai-music` artifact.

The workflow generates three cues for a preview or 16 cues for a full mix. It uses generated audio and original abstract artwork and exports an MP4, thumbnail, YouTube title, and YouTube description. It sends the mood brief to the local model. Use a descriptive mood and instrumentation rather than asking it to copy a film score. Check the license of the checkpoint you install for your intended use.

The script can also run locally from the repository root with the ACE-Step server available and NumPy and Pillow installed.

```bash
python -m scripts.ai_music --title "City After Midnight" \
  --mood "restrained noir jazz, brushed drums, electric piano, warm bass" \
  --minutes 5 --out ai-output
```

## GitHub-hosted CPU test

Select **15 seconds (GitHub CPU)** to generate a short instrumental cue on the standard Ubuntu runner. This experimental mode installs the CPU build of PyTorch and runs ACE-Step locally on the runner without a GPU, account secret, or music API subscription. Find the result in the `original-ai-music-cpu-preview` artifact. The five-minute and one-hour options use the GPU runner described above.
