# Hearing callers in noise

Measured 2027-01-01 on the engine's turn detector (600 ms end-of-turn silence), no network. One synthetic
voice sentence (about 5 s), with 3 s of noise before and after it, noise running throughout. SNR is the voice's
level over the noise. "Heard" is how much of the sentence fell inside the turns the detector produced; "false"
counts turns opened by noise alone.

| Noise | SNR | Energy detector (before) | Silero | Silero + noise suppression (now) |
|---|---|---|---|---|
| White noise | 20 dB | 79% | 94% | 94% |
| White noise | 10 dB | 38% | 94% | 93% |
| White noise | 5 dB | 3% | 94% | 92% |
| White noise | 0 dB | 0%, 1 false | 91% | 92% |
| Pink noise | 5 dB | 5% | 92% | 92% |
| Fan hum | 10 dB | 38% | 93% | 92% |
| Fan hum | 5 dB | 0%, 1 false | 92% | 91% |
| Clicks, door knocks | 20 dB | 94%, 1 false | 93% | 89% |
| Background voices (TV) | 20 dB | 79% | 89% | 89% |
| Background voices (TV) | 10 dB | 38% | 69% | 79% |
| Background voices (TV) | 5 dB | 0% | 38% | 79%, 1 false |

- Quiet room: all three hear the whole sentence (89% to 95%; the rest is the silence trimmed at the edges).
- 15 s of background voices alone: the energy detector opens no turn, the new path opens 2 short ones. Speech-to-text
  of a distant television usually comes back empty, which the engine already ignores.
- Cost: Silero 11 ms and noise suppression 4 ms per second of audio on one core, about 1.5% of a core per call.

Not measured yet: word accuracy of a real speech-to-text vendor on suppressed versus raw audio. If a vendor does
worse on suppressed audio, set `XV_NOISE_SUPPRESSION=off` on the workers.

`tests/test_listening.py` keeps the key cases as regression tests.
