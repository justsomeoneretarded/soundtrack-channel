"""Temporary: where do the encoded peaks come from?"""
import json, re, subprocess, sys
import numpy as np

video = sys.argv[1]
rate = 48000

def stats(args):
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", *args, "-af", "loudnorm=print_format=json", "-f", "null", "-"],
                       capture_output=True, text=True)
    d = json.loads(re.findall(r'\{[^{}]*"input_i"[^{}]*\}', r.stderr)[-1])
    return round(float(d["input_i"]), 2), round(float(d["input_tp"]), 2)

pcm = subprocess.run(["ffmpeg", "-v", "error", "-i", video, "-map", "0:a:0", "-f", "f32le", "-ac", "2", "-ar", str(rate), "-"],
                     capture_output=True, check=True).stdout
x = np.frombuffer(pcm, "<f4").reshape(-1, 2).copy()
print("final file loudness/true peak:", stats(["-i", video, "-map", "0:a:0"]))
print("samples:", len(x), "seconds:", len(x) / rate)
print("DC offset L/R:", x.mean(axis=0).round(5))
print("L/R correlation:", round(float(np.corrcoef(x[:, 0], x[:, 1])[0, 1]), 3))
mid, side = (x[:, 0] + x[:, 1]) / 2, (x[:, 0] - x[:, 1]) / 2
print("RMS mid/side:", round(float(np.sqrt((mid**2).mean())), 4), round(float(np.sqrt((side**2).mean())), 4))
peak = np.abs(x).max(axis=1)
order = np.argsort(peak)[::-1]
shown, top = [], []
for i in order:
    if all(abs(i - j) > rate for j in shown):
        shown.append(i); top.append((round(i / rate, 2), round(float(peak[i]), 3)))
    if len(shown) == 12:
        break
print("loudest moments (s, sample peak):", top)
print("99.99th / 99.9th / median abs sample:", np.quantile(peak, [0.9999, 0.999, 0.5]).round(3))
# Per-minute peak, to see whether peaks are everywhere or a few spikes.
minutes = [round(float(peak[m * 60 * rate:(m + 1) * 60 * rate].max()), 3) for m in range(len(x) // (60 * rate))]
print("peak per minute:", minutes)
spectrum = np.abs(np.fft.rfft(mid[:rate * 30] * np.hanning(rate * 30))) ** 2
freq = np.fft.rfftfreq(rate * 30, 1 / rate)
total = spectrum.sum()
for low, high in ((0, 20), (20, 60), (60, 250), (250, 4000), (4000, 12000), (12000, 16000), (16000, 24000)):
    print(f"energy {low}-{high} Hz: {100 * spectrum[(freq >= low) & (freq < high)].sum() / total:.2f}%")
# Re-encode the decoded audio, scaled back up to the -14 LUFS level, to measure what AAC adds.
i, tp = stats(["-i", video, "-map", "0:a:0"])
gain = -14 - i
x.astype("<f4").tofile("decoded.pcm")
src = ["-f", "f32le", "-ar", str(rate), "-ac", "2", "-i", "decoded.pcm"]
print("decoded at -14 LUFS (no encode):", stats([*src, "-af", f"volume={gain}dB"]) if False else "")
lim = f"volume={gain:.2f}dB,aresample=192000,alimiter=limit={10**(-2.5/20):.4f}:attack=4:release=50:level=false,aresample=48000"
r = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", *src, "-af", lim + ",loudnorm=print_format=json", "-f", "null", "-"], capture_output=True, text=True)
d = json.loads(re.findall(r'\{[^{}]*"input_i"[^{}]*\}', r.stderr)[-1])
print("limited PCM at target:", round(float(d["input_i"]), 2), round(float(d["input_tp"]), 2))
for codec in (["-c:a", "aac", "-b:a", "192k"], ["-c:a", "aac", "-b:a", "320k"], ["-c:a", "aac", "-b:a", "192k", "-cutoff", "18000"],
              ["-c:a", "libopus", "-b:a", "192k"], ["-c:a", "pcm_s24le"]):
    ext = "wav" if codec[1] == "pcm_s24le" else ("ogg" if codec[1] == "libopus" else "m4a")
    subprocess.run(["ffmpeg", "-v", "error", "-y", *src, "-af", lim, *codec, f"t.{ext}"], check=True)
    print("encoded", " ".join(codec[1:]), stats(["-i", f"t.{ext}"]))
