"""Procedural audio: live 'aud' synth SFX for gameplay + WAV chiptune mixer for video.

Live SFX use aud.Sound oscillator generators shaped with fadein/fadeout/limit/cache.
Video soundtrack is synthesized in pure Python (wave + struct) with a cheerful
chiptune melody, bassline, hi-hat noise and all demo sound effects mixed at exact
frame timestamps.
"""

import math
import random
import struct
import wave

DEVICE = None
_SOUNDS = {}


def _get_device():
    global DEVICE
    if DEVICE is not None:
        return DEVICE
    try:
        import aud
        DEVICE = aud.Device()
    except Exception:
        DEVICE = False
    return DEVICE or None


def _tone(kind, freq, dur, vol=0.3, fadein=0.005, slide=None):
    """Build a cached aud sound handle (or None if unavailable)."""
    import aud
    if kind == "square":
        s = aud.Sound.square(freq)
    elif kind == "sine":
        s = aud.Sound.sine(freq)
    elif kind == "triangle":
        s = aud.Sound.triangle(freq)
    else:
        s = aud.Sound.sawtooth(freq)
    fi = min(fadein, dur * 0.4)
    fo_len = min(0.035, dur * 0.5)
    s = s.fadein(0.0, fi).fadeout(max(0.0, dur - fo_len), fo_len).limit(0.0, dur)
    if slide is not None:
        # Simple pitch bend via two segments cross-mixed is overkill; use volume-safe stack
        pass
    return s.volume(vol).cache()


def _noise_burst(dur, vol=0.25, seed=1):
    import aud
    rng = random.Random(seed)
    sr = 48000
    n = int(sr * dur)
    samples = [rng.uniform(-1.0, 1.0) for _ in range(n)]
    # Simple lowpass smoothing so crash sounds crunchy rather than harsh static
    alpha = 0.35
    prev = 0.0
    for i in range(n):
        prev += alpha * (samples[i] - prev)
        samples[i] = prev
    try:
        snd = aud.Sound.buffer(samples, sr, 1)
    except Exception:
        snd = aud.Sound.sawtooth(85)
    return snd.fadeout(max(0.0, dur - 0.05), 0.05).limit(0.0, dur).volume(vol).cache()


def _build_sounds():
    if _SOUNDS:
        return
    _SOUNDS["jump"] = [
        _tone("square", 520, 0.09, 0.22, slide=1),
        _tone("square", 780, 0.08, 0.18),
    ]
    _SOUNDS["land"] = [_tone("triangle", 150, 0.05, 0.14)]
    _SOUNDS["duck"] = [_tone("triangle", 240, 0.07, 0.20)]
    _SOUNDS["milestone"] = [
        _tone("square", 880, 0.08, 0.18),
        _tone("square", 1174.66, 0.12, 0.18),
        _tone("square", 1567.98, 0.16, 0.16),
    ]
    _SOUNDS["start"] = [
        _tone("square", 523.25, 0.09, 0.2),
        _tone("square", 659.25, 0.09, 0.2),
        _tone("square", 1046.5, 0.14, 0.2),
    ]
    _SOUNDS["ui"] = [_tone("sine", 660, 0.05, 0.15)]
    _SOUNDS["crash"] = [
        _tone("sawtooth", 110, 0.32, 0.32),
        _tone("square", 82.41, 0.35, 0.25),
        _noise_burst(0.28, 0.35, seed=7),
    ]


def play_sfx(events, muted=False):
    """Play a list of sfx event names on the default audio device."""
    if muted or not events:
        return
    dev = _get_device()
    if dev is None:
        return
    try:
        _build_sounds()
        for ev in events:
            group = _SOUNDS.get(ev)
            if not group:
                continue
            if ev in ("jump", "milestone", "start") and len(group) > 1:
                # Stagger notes slightly via aud device schedule? aud plays instantly;
                # keep first note crisp to avoid chord mud on jump.
                dev.play(group[0])
            else:
                for snd in group[:2]:
                    dev.play(snd)
    except Exception:
        # Audio never breaks gameplay
        pass


# -----------------------------------------------------------------------------
# Offline WAV synthesis for the rendered gameplay video (44.1 kHz stereo 16-bit)
# -----------------------------------------------------------------------------
SR = 44100


def _note_freq(midi):
    return 440.0 * (2.0 ** ((midi - 69) / 12.0))


def _square_wave(phase, duty=0.5):
    return 1.0 if (phase % 1.0) < duty else -1.0


def _add_note(buf_l, buf_r, start_s, dur_s, freq, vol, wave_kind="square", pan=0.0):
    i0 = max(0, int(start_s * SR))
    n = int(dur_s * SR)
    n_max = len(buf_l) - i0
    if n_max <= 0:
        return
    n = min(n, n_max)
    atk = int(0.006 * SR)
    rel = int(min(0.06, dur_s * 0.35) * SR)
    inv_sr = 1.0 / SR
    gl = vol * (0.7071 - 0.7071 * pan)
    gr = vol * (0.7071 + 0.7071 * pan)
    ph = 0.0
    for k in range(n):
        if wave_kind == "square":
            ph += freq * inv_sr
            v = _square_wave(ph, 0.25 if freq > 600 else 0.5)
        elif wave_kind == "triangle":
            ph = (ph + freq * inv_sr) % 1.0
            v = 4.0 * abs(ph - 0.5) - 1.0
        else:
            ph += freq * inv_sr
            s = math.sin(math.tau * ph)
            v = 1.0 if s > 0 else -1.0  # bright pulse-ish lead
        env = 1.0
        if k < atk:
            env = k / atk
        elif k > n - rel:
            env = max(0.0, (n - k) / rel)
        # Slight decay envelope for plucky retro feel
        env *= (1.0 - 0.35 * (k / n))
        idx = i0 + k
        buf_l[idx] += v * env * gl
        buf_r[idx] += v * env * gr


def _add_noise(buf_l, buf_r, start_s, dur_s, vol, seed=123, decay=0.7, tone=0.0):
    rng = random.Random(seed)
    i0 = max(0, int(start_s * SR))
    n = min(int(dur_s * SR), len(buf_l) - i0)
    if n <= 0:
        return
    prev = 0.0
    ph = 0.0
    for k in range(n):
        t = k / n
        env = (1.0 - t) ** (decay * 3.0)
        if tone > 0.0:
            ph += tone * (1.0 - 0.5 * t) / SR
            v = 0.65 * _square_wave(ph, 0.5) + 0.35 * rng.uniform(-1, 1)
        else:
            raw = rng.uniform(-1, 1)
            prev += 0.5 * (raw - prev)
            v = prev
        buf_l[i0 + k] += v * env * vol * 0.7071
        buf_r[i0 + k] += v * env * vol * 0.7071


def render_soundtrack(wav_path, duration_s, sfx_timeline):
    """Create full stereo chiptune BGM + SFX track.

    sfx_timeline: list of (time_seconds, event_name)
    """
    total_frames = int((duration_s + 0.5) * SR)
    buf_l = [0.0] * total_frames
    buf_r = [0.0] * total_frames

    # --- Upbeat desert chiptune loop (132 BPM, C major / A minor pentatonic) ---
    bpm = 132.0
    beat = 60.0 / bpm
    step = beat / 4.0  # 16th note

    # Lead melody over 4 bars (64 sixteenths): cheerful, bouncy desert groove
    # MIDI notes (0 = rest)
    melody_bars = [
        [72, 0, 76, 0, 79, 0, 76, 74, 72, 0, 69, 0, 72, 0, 0, 0,
         74, 0, 76, 0, 74, 0, 72, 0, 71, 0, 67, 0, 71, 0, 0, 0,
         72, 0, 76, 0, 79, 0, 81, 79, 76, 0, 74, 0, 76, 0, 0, 0,
         77, 76, 74, 0, 72, 0, 74, 71, 72, 0, 0, 0, 67, 71, 72, 0],
    ][0]

    # Second half variation (higher energy)
    melody_b = [
        76, 0, 79, 0, 84, 0, 81, 79, 76, 0, 74, 0, 76, 0, 0, 0,
        77, 0, 79, 0, 81, 0, 79, 76, 74, 0, 72, 0, 74, 0, 0, 0,
        76, 0, 79, 0, 84, 0, 86, 84, 81, 0, 79, 0, 76, 0, 74, 0,
        77, 76, 74, 0, 76, 0, 71, 74, 72, 0, 0, 0, 0, 0, 0, 0,
    ]

    chords_roots = [
        48, 43, 45, 41, 48, 43, 41, 43,  # C G Am F C G F G (8 bars cycle)
    ]
    bass_patterns = [0, 0, 12, 0, 7, 0, 12, 7]  # semitone offsets from chord root

    loop_len_s = 64 * step  # 4 bars per loop, ~7.27s
    t_loop = 0.0
    loop_idx = 0
    while t_loop < duration_s:
        # Choose melody variation for this 4-bar phrase
        mel = melody_b if (loop_idx % 2 == 1) else melody_bars
        for i, note in enumerate(mel):
            ts = t_loop + i * step
            if note > 0 and ts < duration_s:
                _add_note(buf_l, buf_r, ts, step * 1.65, _note_freq(note), 0.095,
                          wave_kind="square", pan=-0.22)
        # 8 bars of bass & drums (128 sixteenths) per loop
        for bar in range(8):
            root = chords_roots[bar]
            for sub in range(16):
                ts = t_loop + (bar * 16 + sub) * step
                if ts >= duration_s:
                    break
                # Bass on 8th notes with pattern
                if sub % 2 == 0:
                    off = bass_patterns[(sub // 2) % 8]
                    _add_note(buf_l, buf_r, ts, step * 1.4, _note_freq(root + off),
                              0.13, wave_kind="triangle", pan=0.0)
                # Kick on quarter beats (0, 4, 8, 12)
                if sub % 4 == 0:
                    _add_noise(buf_l, buf_r, ts, 0.09, 0.22, seed=loop_idx * 999 + bar * 31 + sub,
                               decay=1.4, tone=92.0)
                # Snare/clap on 2 & 4 (4, 12)
                if sub in (4, 12):
                    _add_noise(buf_l, buf_r, ts, 0.08, 0.11, seed=77 + bar * 13 + sub, decay=1.1)
                # Hi-hat on off-8ths (2, 6, 10, 14)
                if sub % 4 == 2:
                    _add_noise(buf_l, buf_r, ts, 0.03, 0.055, seed=55 + sub + bar, decay=2.0)
        t_loop += loop_len_s * 2.0
        loop_idx += 1

    # Gentle fade-in (0.35s) and fade-out at end (last 1.2s)
    fi_n = int(0.35 * SR)
    for k in range(min(fi_n, total_frames)):
        g = k / fi_n
        buf_l[k] *= g
        buf_r[k] *= g
    fo_n = int(1.2 * SR)
    start_fo = max(0, int(duration_s * SR) - fo_n)
    for k in range(start_fo, min(total_frames, start_fo + fo_n)):
        g = max(0.0, 1.0 - (k - start_fo) / fo_n)
        buf_l[k] *= g
        buf_r[k] *= g

    # --- Mix exact game SFX on top ---
    for ts, ev in sfx_timeline:
        if ts >= duration_s:
            continue
        if ev == "jump":
            # Rising arpeggio blip (fast pitch-sweep square)
            _sweep(buf_l, buf_r, ts, 0.11, 420, 980, 0.24)
        elif ev == "land":
            _sweep(buf_l, buf_r, ts, 0.05, 180, 95, 0.16, tone="triangle")
        elif ev == "duck":
            _sweep(buf_l, buf_r, ts, 0.08, 300, 170, 0.2, tone="triangle")
        elif ev == "milestone":
            for j, mnote in enumerate((84, 88, 91, 96)):
                _add_note(buf_l, buf_r, ts + j * 0.055, 0.12, _note_freq(mnote), 0.2,
                          wave_kind="square", pan=0.15)
        elif ev == "start":
            for j, mnote in enumerate((72, 76, 79, 84)):
                _add_note(buf_l, buf_r, ts + j * 0.06, 0.12, _note_freq(mnote), 0.2,
                          wave_kind="square", pan=0.0)
        elif ev == "crash":
            _sweep(buf_l, buf_r, ts, 0.42, 320, 55, 0.32, tone="saw")
            _add_noise(buf_l, buf_r, ts, 0.38, 0.4, seed=4242, decay=0.9)

    # Soft limiter + write 16-bit PCM
    frames_bytes = bytearray()
    for l, r in zip(buf_l, buf_r):
        # tanh soft clip keeps peaks musical
        sl = math.tanh(l * 1.15) * 0.88
        sr = math.tanh(r * 1.15) * 0.88
        il = int(max(-1.0, min(1.0, sl)) * 32767)
        ir = int(max(-1.0, min(1.0, sr)) * 32767)
        frames_bytes += struct.pack("<hh", il, ir)

    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(bytes(frames_bytes))
    return wav_path


def _sweep(buf_l, buf_r, start_s, dur_s, f0, f1, vol, tone="square"):
    i0 = max(0, int(start_s * SR))
    n = min(int(dur_s * SR), len(buf_l) - i0)
    if n <= 0:
        return
    ph = 0.0
    for k in range(n):
        t = k / n
        f = f0 + (f1 - f0) * t
        ph += f / SR
        if tone == "triangle":
            p = ph % 1.0
            v = 4.0 * abs(p - 0.5) - 1.0
        elif tone == "saw":
            v = 2.0 * (ph % 1.0) - 1.0
        else:
            v = _square_wave(ph, 0.5)
        env = (1.0 - t) ** 0.8
        buf_l[i0 + k] += v * env * vol * 0.7071
        buf_r[i0 + k] += v * env * vol * 0.7071
