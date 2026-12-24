"""Audio signatures, rhythm and variety checks, and post-encode loudness verification."""
import json
import re
import subprocess

import numpy as np

from soundtrack.common import AUDIO_BITRATE, FFMPEG
from scripts.ai_plan import CALM, PACE
LOUDNESS = {"Sleeping": -20, "Meditation": -18, "Reading": -16, "Relaxation": -16,
            "Study": -14, "Work / Focus": -14}
TARGET_LUFS = -14  # YouTube's playback reference; anything louder is turned down and loses dynamics.
# The encoded file only needs to stay clear of clipping: YouTube decodes and re-encodes every
# upload. Holding it to -1 dBTP forced bass-heavy mixes 2-3 dB under the loudness target.
PEAK_LIMIT = -0.1


def decoded_audio(path, rate=6000):
    result = subprocess.run(FFMPEG + [
        "-i", str(path), "-map", "0:a:0", "-ac", "1", "-ar", str(rate), "-f", "f32le", "-",
    ], check=True, capture_output=True)
    return np.frombuffer(result.stdout, dtype="<f4")


def signature(path):
    samples = decoded_audio(path)
    blocks = np.array_split(samples, 48)
    if any(len(block) < 1024 for block in blocks):
        return None
    # Coarse moving spectral and amplitude signature, insensitive to constant gain.
    bands = []
    for block in blocks:
        frames = np.lib.stride_tricks.sliding_window_view(block, 1024)[::512]
        power = (abs(np.fft.rfft(frames * np.hanning(1024))) ** 2).mean(axis=0)
        bands.append([max(1e-12, power[a:b].sum()) for a, b in
                      zip((4, 9, 19, 38, 76, 152), (9, 19, 38, 76, 152, 350))])
    features = np.log10(bands)
    features -= features.mean(axis=0)
    norm = np.linalg.norm(features)
    if norm < 0.35:
        return None
    return {"seconds": round(len(samples) / 6000, 2),
            "shape": np.round(features.ravel() * 100 / norm).astype(int).tolist()}


def same_cue(left, right):
    if left["sha256"] == right["sha256"] or left["seed"] == right["seed"]:
        return True
    a, b = left.get("signature"), right.get("signature")
    if not a or not b or abs(a["seconds"] - b["seconds"]) > 0.4:
        return False
    x, y = np.array(a["shape"]), np.array(b["shape"])
    return bool((x @ y) > 0.997 * np.linalg.norm(x) * np.linalg.norm(y))


def scan(samples, sr=6000, target_bpm=None, target_range=None):
    frames = np.lib.stride_tricks.sliding_window_view(samples, 512)[::120]
    spectra = abs(np.fft.rfft(frames * np.hanning(512)))
    onset = np.maximum(np.diff(np.log1p(10 * spectra), axis=0), 0).mean(axis=1)
    fluctuation = onset - onset.mean()
    energy = np.dot(fluctuation, fluctuation)
    if energy < 1e-10:
        return {"bpm": None, "confidence": 0}
    lags = np.arange(16, 76)
    autocorrelation = np.array([np.dot(fluctuation[i:], fluctuation[:-i]) / energy for i in lags])
    score = autocorrelation.copy()
    if target_bpm or target_range:
        # Prefer the intended octave only when observed correlation supports it.
        low, high = target_range or (target_bpm * 0.95, target_bpm * 1.05)
        bpm = 3000 / lags
        matching = ((bpm >= low) & (bpm <= high)) | ((bpm * 2 >= low) & (bpm * 2 <= high))
        score += 0.05 * matching
    best = int(score.argmax())
    return {"bpm": round(3000 / lags[best], 1), "confidence": round(float(autocorrelation[best]), 3)}


def _block_features(samples, sr=6000, block_seconds=2):
    """Per-block chroma (harmony) and band energies (timbre), one row per two seconds."""
    size = sr * block_seconds
    blocks = len(samples) // size
    if blocks < 6:
        return None, None
    chroma, bands = [], []
    frequencies = np.fft.rfftfreq(2048, 1 / sr)
    usable = (frequencies >= 55) & (frequencies <= 2000)
    pitch = np.round(69 + 12 * np.log2(frequencies[usable] / 440)).astype(int) % 12
    edges = (0, 9, 19, 38, 76, 152, 350, 1025)
    for index in range(blocks):
        block = samples[index * size:(index + 1) * size]
        frames = np.lib.stride_tricks.sliding_window_view(block, 2048)[::1024]
        power = (np.abs(np.fft.rfft(frames * np.hanning(2048), axis=1)) ** 2).mean(axis=0)
        notes = np.bincount(pitch, weights=power[usable], minlength=12)
        chroma.append(notes / max(float(np.linalg.norm(notes)), 1e-12))
        bands.append(np.log10(np.maximum([power[a:b].sum() for a, b in zip(edges, edges[1:])], 1e-12)))
    return np.array(chroma), np.array(bands)


def variety(samples, purpose="General listening", sr=6000):
    """How much a cue moves: harmonic change, repetition, and the longest unchanging stretch.

    harmonic_change: share of two-second steps where the harmony clearly changes.
    repetition: the largest share of blocks that are near-exact copies of the block a fixed
    4–16 s later. Composed music repeats themes, but with changes; a stuck loop repeats
    exactly, at one period, all the way through. stalled_seconds: the longest run where
    neither harmony nor timbre moves. Sleep and meditation music is meant to be still, so
    those purposes are reported but never flagged.
    """
    chroma, bands = _block_features(samples, sr)
    if chroma is None:
        return {"harmonic_change": None, "repetition": None, "stalled_seconds": 0, "loopy": False}
    steps = (chroma[1:] * chroma[:-1]).sum(axis=1)
    harmonic_change = float(np.mean(steps < 0.9))
    timbre = bands - bands.mean(axis=0)
    # Timbre in fixed units (1 = 10 dB) so near-silent bands cannot dominate through noise.
    features = np.hstack([chroma * 3, timbre])
    features /= np.maximum(np.linalg.norm(features, axis=1, keepdims=True), 1e-9)
    count = len(features)
    repetition = max((float(np.mean((features[lag:] * features[:-lag]).sum(axis=1) > 0.995))
                      for lag in range(2, 9) if count - lag >= 4), default=0.0)
    still = np.r_[False, (features[1:] * features[:-1]).sum(axis=1) > 0.995]
    longest, run = 0, 0
    for flag in still:
        run = run + 1 if flag else 0
        longest = max(longest, run)
    stalled = 2 * (longest + 1) if longest else 0
    loopy = purpose not in CALM and (repetition > 0.8 or stalled >= max(30, 0.4 * count * 2))
    return {"harmonic_change": round(harmonic_change, 3), "repetition": round(repetition, 3),
            "stalled_seconds": stalled, "loopy": bool(loopy)}


def pulse_score(waves, bpm, purpose):
    """Share of 12-second windows whose measured beat matches the requested tempo."""
    if not bpm or not waves:
        return 1.0
    low, high = PACE.get(purpose) or (bpm - 5, bpm + 5)
    return sum(w["confidence"] >= 0.18 and w["bpm"] is not None
               and any(low <= w["bpm"] * factor <= high for factor in (0.5, 1, 2))
               for w in waves) / len(waves)


def check_cue(cue, purpose, house=False):
    samples = decoded_audio(cue)
    frames = samples[:len(samples) // 6000 * 6000].reshape(-1, 6000)
    if len(frames) < 2:
        raise RuntimeError("ACE-Step returned too little audio to assess")
    rms = np.sqrt(np.mean(frames**2, axis=1))
    if np.percentile(rms, 85) < 0.0005:
        raise RuntimeError("ACE-Step returned near-silent audio")
    tempo = PACE.get(purpose)
    windows = [scan(samples[start:start + 72000], target_bpm=120 if house and not tempo else None,
                    target_range=tempo)
               for start in range(0, len(samples) - 71999, 72000)]
    return windows, variety(samples, purpose)


def audit_mix(path, timeline, purpose, house, target, output, *, visual_seconds=None, cues=()):
    sample = decoded_audio(path)
    whole = sample[:len(sample) // 6000 * 6000].reshape(-1, 6000)
    levels = 20 * np.log10(np.maximum(np.sqrt(np.mean(whole**2, axis=1)), 1e-9))
    joins = []
    for when, _ in timeline[1:]:
        i = int(when)
        before = levels[max(0, i - 5):i]
        after = levels[i:i + 5]
        if len(before) and len(after):
            joins.append({"seconds": round(when, 2), "level_change_db":
                          round(float(np.median(after) - np.median(before)), 1),
                          "minimum_dbfs": round(float(min(after)), 1)})
    quiet = np.flatnonzero(levels[2:-6] < -38)
    runs = np.split(quiet, np.flatnonzero(np.diff(quiet) != 1) + 1)
    tempo = PACE.get(purpose) or ((115, 128) if house and purpose not in CALM else None)
    windows = [scan(sample[start:start + 72000], target_range=tempo)
               for start in range(0, len(sample) - 71999, 72000)]
    supported = [row["bpm"] for row in windows if row["confidence"] >= 0.18]
    in_range = (sum(any(tempo[0] <= bpm * factor <= tempo[1] for factor in (1, 2, 0.5))
                    for bpm in supported) if tempo else None)
    integrated, peak = loudness(path)
    # Missing a day is worse than a peak a fraction of a dB high: only real clipping stops a run.
    if peak > 0.5:
        raise RuntimeError(f"Final decoded true peak is {peak:.1f} dBTP after correction")
    warnings = [] if peak <= PEAK_LIMIT + 0.1 else [f"The encoded true peak is {peak:.1f} dBTP, slightly high."]
    if any(abs(join["level_change_db"]) >= 5 or join["minimum_dbfs"] < -35 for join in joins):
        warnings.append("Some joins have a noticeable level change or dip.")
    longest = max(map(len, runs), default=0)
    if tempo and (not supported or in_range < len(windows) * 0.7):
        warnings.append("The measured pulse does not consistently support the requested tempo range.")
    if tempo and longest >= 3:
        warnings.append("A quiet break may interrupt the beat.")
    if abs(integrated - target) > 2:
        warnings.append("The encoded mix differs from the loudness target by more than 2 LU.")
    report = {"purpose": purpose, "target_lufs": target, "integrated_lufs": integrated,
              "true_peak_dbtp": peak, "joins": joins, "longest_quiet_seconds": longest,
              "tempo_target_bpm": tempo, "windows_in_tempo_range": in_range,
              "windows_with_detectable_pulse": len(supported), "windows_analyzed": len(windows),
              "warnings": warnings}
    if cues:
        flagged = [cue["chapter"] for cue in cues if (cue.get("variety") or {}).get("loopy")]
        changes = [cue["variety"]["harmonic_change"] for cue in cues
                   if (cue.get("variety") or {}).get("harmonic_change") is not None]
        report["hour"] = {
            "keys": sorted({cue["key"] for cue in cues if cue.get("key")}),
            "lead_instruments": sorted({cue["lead"] for cue in cues if cue.get("lead")}),
            "tempo_range_bpm": [min(cue["bpm"] for cue in cues), max(cue["bpm"] for cue in cues)]
            if all(cue.get("bpm") for cue in cues) else None,
            "mean_harmonic_change": round(float(np.mean(changes)), 3) if changes else None,
            "loopy_cues": flagged,
        }
        report["cues"] = cues
        if flagged:
            warnings.append(f"{len(flagged)} cue(s) sound loop-like: {', '.join(flagged)}.")
        report["warnings"] = warnings
    if visual_seconds is not None:
        report["unique_reel_seconds"] = round(visual_seconds, 1)
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(f"Final export: {integrated:.1f} LUFS, {peak:.1f} dBTP. {len(warnings)} quality warnings.", flush=True)


def loudness(path):
    result = subprocess.run(FFMPEG + [
        "-loglevel", "info", "-i", str(path), "-map", "0:a:0", "-af",
        "loudnorm=print_format=json", "-f", "null", "-",
    ], check=True, capture_output=True, text=True)
    matches = re.findall(r'\{[^{}]*"input_i"[^{}]*\}', result.stderr)
    if not matches:
        raise RuntimeError("Could not measure final encoded loudness")
    stats = json.loads(matches[-1])
    integrated, peak = float(stats["input_i"]), float(stats["input_tp"])
    if not np.isfinite(integrated) or not np.isfinite(peak):
        raise RuntimeError("Final export contains no measurable audio")
    return integrated, peak


def protect_peaks(path, attempts=3):
    """Turn the encoded audio down if its peaks would clip. Re-encoding can push them back up,
    so check again and repeat (a real house mix needed a second pass)."""
    for attempt in range(attempts):
        _, peak = loudness(path)
        if peak <= PEAK_LIMIT:
            return
        temporary = path.with_name("peak-corrected.mp4")
        subprocess.run(FFMPEG + [
            "-i", str(path), "-map", "0:v:0", "-map", "0:a:0", "-map_chapters", "0",
            "-c:v", "copy", "-c:a", "aac", "-b:a", AUDIO_BITRATE,
            "-af", f"volume={PEAK_LIMIT - peak - 0.6 - 0.4 * attempt:.2f}dB", "-movflags", "+faststart", str(temporary),
        ], check=True)
        temporary.replace(path)