"""Arrange AI-generated cues using measured intensity and transition compatibility."""
from dataclasses import replace

import numpy as np

from soundtrack.common import RATE

ARC = [0.12, 0.50, 0.72, 0.34, 0.62, 0.96, 0.18]


def profile(audio):
    """Estimate intensity, pitch-class balance at each end, and rhythmic pulse."""
    mono = audio[::8].mean(axis=1)
    sample_rate = RATE // 8
    frames = np.lib.stride_tricks.sliding_window_view(mono, 2048)[::300]
    spectra = np.abs(np.fft.rfft(frames * np.hanning(2048), axis=1))
    frequencies = np.fft.rfftfreq(2048, 1 / sample_rate)
    harmonic = (frequencies >= 55) & (frequencies <= 1800)
    pitch = np.round(69 + 12 * np.log2(frequencies[harmonic] / 440)).astype(int) % 12
    chroma = np.stack([spectra[:, harmonic][:, pitch == note].sum(axis=1) for note in range(12)], axis=1)

    def edge(rows):
        weights = rows.sum(axis=0)
        return weights / max(np.linalg.norm(weights), 1e-9)

    attacks = np.maximum(np.diff(spectra, axis=0), 0).sum(axis=1)
    pulse = None
    if len(attacks) >= 30:
        attacks -= attacks.mean()
        lags = np.arange(7, 21)
        correlations = np.array([np.dot(attacks[lag:], attacks[:-lag]) for lag in lags])
        peak = int(correlations.argmax())
        if correlations[peak] > np.dot(attacks, attacks) * 0.15:
            pulse = 1200 / lags[peak]
    intensity = float(np.percentile(np.sqrt(np.mean(frames**2, axis=1)), 75))
    return intensity, edge(chroma[:100]), edge(chroma[-100:]), pulse


def remove_long_gaps(audio, passages):
    """Shorten only sustained, unusually quiet gaps, retaining their edges."""
    start, end = passages[0].start, passages[-1].end
    window = RATE // 4
    blocks = (end - start) // window
    probe = audio[start:start + blocks * window:12].reshape(blocks, -1, 2)
    rms = np.sqrt(np.mean(probe**2, axis=(1, 2)))
    quiet = np.flatnonzero(rms < max(0.0003, np.percentile(rms, 75) * 0.035))
    spans = np.split(quiet, np.flatnonzero(np.diff(quiet) != 1) + 1)
    cuts = [(start + (span[0] + 2) * window, start + (span[-1] - 1) * window)
            for span in spans if len(span) >= 12 and span[0] > 0 and span[-1] < blocks - 1]
    if not cuts:
        return passages

    kept = []
    for passage in passages:
        cursor = passage.start
        for left, right in cuts:
            if left >= passage.end:
                break
            if right <= cursor:
                continue
            if left > cursor:
                kept.append(replace(passage, start=cursor, end=left))
            cursor = max(cursor, right)
        if cursor < passage.end:
            kept.append(replace(passage, start=cursor))
    return kept


def rhythmic_overlap(previous, current):
    """Choose an overlap that lines up attack envelopes when both sides have a pulse."""
    frame = RATE // 50
    maximum = min(4 * RATE, len(previous), len(current) // 4) // frame
    if maximum < 75:
        return min(len(previous), len(current) // 4, 2 * RATE)
    left = previous[-maximum * frame::12].reshape(maximum, -1, 2)
    right = current[:maximum * frame:12].reshape(maximum, -1, 2)

    def attacks(samples):
        rms = np.sqrt(np.mean(samples**2, axis=(1, 2)))
        return np.maximum(np.diff(rms, prepend=rms[0]), 0)

    a, b = attacks(left), attacks(right)
    if max(a) < 0.001 or max(b) < 0.001:
        return min(maximum, 125) * frame
    candidates = range(75, maximum + 1, 2)
    length = max(candidates, key=lambda n: float(a[-n:] @ b[:n]) /
                 max(float(np.linalg.norm(a[-n:]) * np.linalg.norm(b[:n])), 1e-8)
                 - 0.0008 * abs(n - 125))
    return length * frame


def order_passages(sources, passages, purpose="General listening", rhythmic=False, planned=None):
    """Order the cues and trim long silences. Returns (passages, usable frames).

    planned: a fixed cue order (the cue plan already follows an energy arc and a key path);
    without one, cues are ordered by measured intensity and how well they join.
    """
    groups = [[p for p in passages if p.source == index] for index in range(len(sources))]
    if planned is not None:
        return _trimmed(sources, groups, list(planned))
    profiles = [profile(audio[group[0].start:group[-1].end]) for audio, group in zip(sources, groups)]
    ranked = sorted(range(len(sources)), key=lambda i: profiles[i][0])
    ranks = {index: rank / max(1, len(ranked) - 1) for rank, index in enumerate(ranked)}
    order = []
    # Reserve the gentlest cue for the close, then select by intensity and fit at the join.
    closing = ranked.pop(0) if len(ranked) > 1 and not rhythmic else None
    arc = ([0.45, 0.60, 0.66, 0.62, 0.62] if rhythmic else
           [0.26, 0.40, 0.46, 0.38, 0.24] if purpose in
           {"Study", "Work / Focus", "Reading", "Relaxation", "Meditation", "Sleeping"} else ARC)
    while ranked:
        target = np.interp(len(order) / max(1, len(sources) - 1), np.linspace(0, 1, len(arc)), arc)

        def cost(candidate):
            score = abs(ranks[candidate] - target)
            if order:
                _, _, tail, previous_bpm = profiles[order[-1]]
                _, head, _, bpm = profiles[candidate]
                score += 0.45 * (1 - float(np.dot(tail, head)))
                if bpm and previous_bpm:
                    ratio = bpm / previous_bpm
                    score += (0.65 if rhythmic else 0.22) * min(abs(np.log2(ratio * shift)) for shift in (0.5, 1, 2))
            return score

        chosen = min(ranked, key=cost)
        order.append(chosen)
        ranked.remove(chosen)
    if closing is not None:
        order.append(closing)
    return _trimmed(sources, groups, order)


def _trimmed(sources, groups, order):
    edited = [p for index in order for p in remove_long_gaps(sources[index], groups[index])]
    available = sum(p.end - p.start for p in edited)
    for before, after in zip(edited, edited[1:]):
        if before.source != after.source or before.end != after.start:
            available -= min(4 * RATE, (after.end - after.start) // 4)
    return edited, available
