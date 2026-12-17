import { Midi } from "@tonejs/midi";

export interface ParsedMidiNote {
  midi: number;
  time: number;
  duration: number;
  ticks: number;
  velocity: number;
}

export interface ParsedMidi {
  name: string;
  duration: number;
  notes: ParsedMidiNote[];
}

export async function parseMidiBlob(blob: Blob, fallbackName: string): Promise<ParsedMidi> {
  const buffer = await blob.arrayBuffer();
  const midi = new Midi(buffer);
  const notes: ParsedMidiNote[] = [];
  for (const track of midi.tracks) {
    for (const note of track.notes) {
      if (typeof note.midi !== "number") continue;
      if (note.duration <= 0) continue;
      notes.push({ midi: note.midi, time: Math.max(0, note.time), duration: note.duration, ticks: note.ticks, velocity: note.velocity });
    }
  }
  notes.sort((a, b) => (a.time - b.time) || (a.midi - b.midi));
  const last = notes.reduce((max, n) => Math.max(max, n.time + n.duration), 0);
  return {
    name: midi.name || fallbackName,
    duration: Math.max(1, last + 0.5),
    notes,
  };
}
