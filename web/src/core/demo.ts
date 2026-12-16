/** Synthesized piano-like demo melody so the app can be tried without a file. */
const NOTE_FREQ: Record<string, number> = {
  C4: 261.63, D4: 293.66, E4: 329.63, F4: 349.23, G4: 392.0, A4: 440.0, B4: 493.88,
  C5: 523.25, D5: 587.33, E5: 659.25, F5: 698.46, G5: 783.99, A5: 880.0, B5: 987.77,
  C3: 130.81, E3: 164.81, G3: 196.0, B3: 246.94, D3: 146.83, F3: 174.61, A3: 220.0,
};

const MELODY: [string, number][] = [
  ["E5", 0.42], ["D5", 0.21], ["C5", 0.21], ["D5", 0.42], ["E5", 0.42], ["G5", 0.42],
  ["E5", 0.21], ["D5", 0.21], ["C5", 0.42], ["D5", 0.42], ["E5", 0.42], ["C5", 0.84],
  ["A4", 0.42], ["C5", 0.21], ["E5", 0.21], ["D5", 0.42], ["C5", 0.42], ["A4", 0.42],
  ["G4", 0.21], ["A4", 0.21], ["C5", 0.42], ["E5", 0.42], ["D5", 0.42], ["C5", 0.84],
];

const BASS: [string, number][] = [
  ["C3", 1.26], ["G3", 1.26], ["A3", 1.26], ["F3", 1.26], ["C3", 1.26], ["E3", 1.26],
];

export function makeDemoAudio(sr: number): { left: Float32Array; right: Float32Array } {
  const beat = 0.44;
  const leadIn = 0.35;
  const noteTotal = MELODY.reduce((sum, [, d]) => sum + d, 0);
  const duration = leadIn + noteTotal + 2.2;
  const n = Math.ceil(duration * sr);
  const left = new Float32Array(n);
  const right = new Float32Array(n);

  const addNote = (freq: number, startSec: number, holdSec: number, gain: number, pan: number) => {
    const start = Math.floor(startSec * sr);
    const len = Math.min(n - start, Math.floor((holdSec + 1.6) * sr));
    if (len <= 0) return;
    const partials = [1, 2, 3, 4, 5, 6];
    const amps = [1, 0.42, 0.22, 0.12, 0.07, 0.04];
    const decay = [2.6, 3.4, 4.4, 5.5, 6.8, 8.0];
    for (let i = 0; i < len; i++) {
      const t = i / sr;
      const attack = Math.min(1, t / 0.004);
      let sample = 0;
      for (let p = 0; p < partials.length; p++) {
        const f = freq * partials[p] * (1 + 0.0007 * p * p);
        if (f > sr / 2.2) continue;
        sample += Math.sin(2 * Math.PI * f * t) * amps[p] * Math.exp(-t / (decay[p] * Math.max(0.35, holdSec + 0.6)));
      }
      const release = t > holdSec ? Math.exp(-(t - holdSec) * 5.5) : 1;
      const v = sample * attack * release * gain;
      left[start + i] += v * (0.5 * (1 - pan) + 0.25);
      right[start + i] += v * (0.5 * (1 + pan) + 0.25);
    }
  };

  let cursor = leadIn;
  for (const [note, dur] of MELODY) {
    const freq = NOTE_FREQ[note];
    if (freq) addNote(freq, cursor, dur * 0.92, 0.26, 0.12 * Math.sin(cursor * 2.1));
    cursor += dur * beat;
  }
  let bassCursor = leadIn;
  for (const [note, dur] of BASS) {
    const freq = NOTE_FREQ[note];
    if (freq) addNote(freq, bassCursor, dur * 0.5, 0.18, -0.2);
    bassCursor += dur * beat;
  }

  let peak = 0;
  for (let i = 0; i < n; i++) peak = Math.max(peak, Math.abs(left[i]), Math.abs(right[i]));
  if (peak > 0) {
    const g = Math.pow(10, -1 / 20) / peak;
    for (let i = 0; i < n; i++) {
      left[i] *= g;
      right[i] *= g;
    }
  }
  return { left, right };
}
