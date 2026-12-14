"""A stand-in for the ACE-Step API that returns synthetic music, for end-to-end tests.

Each request gets audio built from its seed: chords that change every couple of seconds and
a click track at the requested tempo, so fingerprints differ and the beat can be measured.
With loop=True every cue is one four-second pattern repeated, which the variety check flags.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import threading
import wave

import numpy as np

RATE = 48000


def music(seconds, seed, bpm=None, loop=False):
    rng = np.random.default_rng(seed)
    total = int(seconds * RATE)
    t = np.arange(total) / RATE
    roots = rng.choice([220.0, 246.9, 261.6, 293.7, 329.6, 349.2, 392.0], size=max(1, int(seconds // 2) + 1))
    if loop:
        roots = np.resize(roots[:2], len(roots))
    signal = np.zeros(total)
    for index, root in enumerate(roots):
        start, end = index * 2 * RATE, min(total, (index + 1) * 2 * RATE)
        if start >= total:
            break
        span = t[start:end]
        for ratio in (1, 1.26, 1.5):
            signal[start:end] += 0.08 * np.sin(2 * np.pi * root * ratio * span)
    if bpm:
        step = int(RATE * 60 / bpm)
        click = np.exp(-np.arange(2400) / 300) * 0.5
        for start in range(0, total - len(click), step):
            signal[start:start + len(click)] += click
    signal *= np.minimum(1, np.minimum(t / 0.5, (seconds - t) / 0.5))
    stereo = np.stack([signal, signal * 0.95], axis=1)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(RATE)
        handle.writeframes((np.clip(stereo, -1, 1) * 32000).astype("<i2").tobytes())
    return buffer.getvalue()


class FakeACEStep:
    def __init__(self, loop=False):
        self.loop, self.requests, self.tasks = loop, [], {}
        handler = self._handler()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()

    def _handler(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _json(self, data):
                payload = json.dumps({"code": 200, "data": data}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/release_task":
                    fake.requests.append(body)
                    task = f"task-{len(fake.tasks)}"
                    fake.tasks[task] = body
                    return self._json({"task_id": task})
                if self.path == "/query_result":
                    task = body["task_id_list"][0]
                    return self._json([{"status": 1, "result": json.dumps([{"file": f"/v1/audio?task={task}"}])}])
                self.send_error(404)

            def do_GET(self):
                task = self.path.split("task=")[-1]
                request = fake.tasks[task]
                audio = music(request["audio_duration"], request["seed"], request.get("bpm"), fake.loop)
                self.send_response(200)
                self.send_header("Content-Length", str(len(audio)))
                self.end_headers()
                self.wfile.write(audio)

        return Handler
