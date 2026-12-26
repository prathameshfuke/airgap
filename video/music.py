"""An original, quiet soundtrack at 96 bpm, so every cut in film.html lands on a beat, with a voice over it. Usage: python video/music.py out.wav 56.25

The lines in voice/ are spoken by an AI voice (Sarvam, sophia_en_conversational)."""
import sys
import wave
from pathlib import Path

import numpy as np

RATE, BEAT = 48_000, 60 / 96
out, seconds = sys.argv[1], float(sys.argv[2])
n = int(RATE * seconds)
mix = np.zeros((n, 2))
rng = np.random.default_rng(4)


def hz(midi: float) -> float:
    return 440 * 2 ** ((midi - 69) / 12)


def add(sound: np.ndarray, at: float, gain: float, pan: float = 0.0) -> None:
    i = int(at * RATE)
    sound = sound[: max(0, n - i)]
    mix[i : i + len(sound), 0] += sound * gain * (1 - max(0, pan))
    mix[i : i + len(sound), 1] += sound * gain * (1 + min(0, pan))


def pad(note: float, length: float) -> np.ndarray:
    t = np.arange(int(length * RATE)) / RATE
    env = np.minimum(1, t / 0.9) * np.minimum(1, (length - t) / 1.2)
    return env * sum(np.sin(2 * np.pi * hz(note + d) * k * t + k) / k**2.2 for d in (-0.05, 0.05) for k in (1, 2, 3))


def pluck(note: float) -> np.ndarray:
    t = np.arange(int(1.6 * RATE)) / RATE
    return np.exp(-t * 4.2) * np.minimum(1, t / 0.004) * (np.sin(2 * np.pi * hz(note) * t) + 0.35 * np.exp(-t * 9) * np.sin(4 * np.pi * hz(note) * t))


def kick() -> np.ndarray:
    t = np.arange(int(0.35 * RATE)) / RATE
    return np.exp(-t * 13) * np.sin(2 * np.pi * (46 * t + 3.2 * (1 - np.exp(-t * 32))))


def hat() -> np.ndarray:
    t = np.arange(int(0.06 * RATE)) / RATE
    return np.exp(-t * 85) * np.diff(rng.standard_normal(len(t) + 1))


chords = [(50, 57, 62, 66, 69), (47, 54, 59, 62, 66), (43, 50, 59, 62, 66), (45, 52, 57, 61, 64)]  # D, Bm, Gmaj7, A
bars = int(np.ceil(seconds / (4 * BEAT)))
for bar in range(bars):
    at, chord, last = bar * 4 * BEAT, chords[bar % 4] if bar < bars - 2 else chords[0], bar >= bars - 2
    for j, note in enumerate(chord):
        add(pad(note, 4 * BEAT + 1.1), at, 0.05 if j else 0.09, (j - 2) * 0.25)
    if bar and not last:
        for eighth, step in enumerate((2, 3, 4, 3, 2, 4, 3, 4)):
            add(pluck(chord[step] + 12), at + eighth * BEAT / 2, 0.075 if eighth % 2 else 0.1, 0.35 if eighth % 2 else -0.35)
    if 1 < bar < bars - 2:
        for beat in range(4):
            if beat % 2 == 0:
                add(kick(), at + beat * BEAT, 0.34)
            add(hat(), at + (beat + 0.5) * BEAT, 0.022, 0.3)
wet = mix.copy()
for delay, gain in ((0.031, 0.25), (0.067, 0.2), (0.113, 0.16), (0.187, 0.12), (0.293, 0.09)):  # a small room
    d = int(delay * RATE)
    wet[d:, 0] += mix[:-d, 1] * gain
    wet[d:, 1] += mix[:-d, 0] * gain
t = np.arange(n) / RATE
wet *= (np.minimum(1, t / 0.4) * np.minimum(1, (seconds - t) / 2.5))[:, None]
wet = np.tanh(wet / np.abs(wet).max() * 1.1) * 0.7
# One spoken line for each scene, at the second it starts. The music dips under it.
voice, under, free = np.zeros(n), np.zeros(n), 0.0
for line, at in enumerate((0.05, 5.15, 9.4, 14.1, 19.05, 25.4, 30.5, 35.6, 40.1, 44.1, 52.15)):
    with wave.open(str(Path(__file__).parent / "voice" / f"{line}.wav")) as f:
        assert (f.getframerate(), f.getnchannels()) == (RATE, 1)
        x = np.frombuffer(f.readframes(f.getnframes()), "<i2") / 32768
    on = np.nonzero(np.convolve(np.abs(x), np.ones(480) / 480, "same") > 0.03 * np.abs(x).max())[0]
    x = x[on[0] : on[-1] + 1440] / np.sqrt((x[np.abs(x) > 0.02] ** 2).mean()) * 0.17
    i = int(at * RATE)
    assert at >= free and i + len(x) <= n, f"line {line} does not fit"
    free = at + len(x) / RATE
    voice[i : i + len(x)] += x
    under[max(0, i - RATE // 10) : i + len(x) + RATE // 10] = 1
under = np.convolve(under, np.ones(RATE // 5) / (RATE // 5), "same")
wet = np.tanh(wet * (1 - 0.62 * under)[:, None] + voice[:, None]) * 0.92
with wave.open(out, "wb") as f:
    f.setnchannels(2), f.setsampwidth(2), f.setframerate(RATE)
    f.writeframes((wet * 32767).astype("<i2").tobytes())
