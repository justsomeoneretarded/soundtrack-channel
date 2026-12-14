"""Summarise a finished AI mix as Markdown, for the workflow's run summary and log."""
import json
from pathlib import Path
import sys


def report(output):
    output = Path(output)
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    quality = json.loads((output / "audio-quality.json").read_text(encoding="utf-8"))
    hour = quality.get("hour") or {}
    lines = [f"## {manifest['youtube_title']}", "",
             f"- **Loudness:** {quality['integrated_lufs']:.1f} LUFS (target {quality['target_lufs']}), "
             f"true peak {quality['true_peak_dbtp']:.1f} dBTP",
             f"- **Keys:** {', '.join(hour.get('keys') or []) or '—'}; **tempo:** "
             f"{'–'.join(str(b) for b in hour.get('tempo_range_bpm') or []) or '—'} BPM",
             f"- **Leads:** {', '.join(hour.get('lead_instruments') or []) or '—'}",
             f"- **Short:** {'yes' if manifest.get('short') else 'no'}; **thumbnails:** {len(manifest.get('thumbnails', []))}",
             f"- **Warnings:** {'; '.join(quality['warnings']) or 'none'}", "",
             "| Cue | Key | BPM | Harmonic change | Loop score | Loop-like |", "| --- | --- | --- | --- | --- | --- |"]
    for cue in quality.get("cues", []):
        variety = cue.get("variety") or {}
        lines.append(f"| {cue['chapter']} | {cue.get('key', '')} | {cue.get('bpm') or ''} | "
                     f"{variety.get('harmonic_change')} | {variety.get('repetition')} | "
                     f"{'⚠️' if variety.get('loopy') else 'no'} |")
    lines += ["", "**Title options**", ""] + [f"{index}. {title}" for index, title in
                                               enumerate(manifest["title_options"], 1)]
    if manifest.get("chapters"):
        lines += ["", "**Chapters**", ""] + [f"- {c['timestamp']} {c['title']}" for c in manifest["chapters"]]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    print(report(sys.argv[1]))
