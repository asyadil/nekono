export interface PrepareParams {
  sr: number;
  cand_delta: number;
  threshold: number;
  preroll_ms: number;
  min_slice_ms: number;
  tail_db: number;
  tail_floor_db: number;
  long_ms: number;
  long_k: number;
}

export interface PlayParams {
  chord_window: number;
  fade_in_ms: number;
  xfade_ms: number;
  release_ms: number;
  tail_fade_ms: number;
  min_hold_ms: number;
  policy: "cut" | "layer";
  max_voices: number;
  blocksize: number;
  master_gain: number;
  loop: boolean;
}

export const DEFAULTS_PREPARE: PrepareParams = {
  sr: 44100,
  cand_delta: 0.03,
  threshold: 0.2,
  preroll_ms: 10,
  min_slice_ms: 80,
  tail_db: 45,
  tail_floor_db: -60,
  long_ms: 350,
  long_k: 2.0,
};

export const DEFAULTS_PLAY: PlayParams = {
  chord_window: 0.04,
  fade_in_ms: 3,
  xfade_ms: 12,
  release_ms: 120,
  tail_fade_ms: 30,
  min_hold_ms: 120,
  policy: "cut",
  max_voices: 8,
  blocksize: 256,
  master_gain: 0.8,
  loop: false,
};

export const SLICE_PARAMS = [
  "threshold",
  "min_slice_ms",
  "tail_db",
  "tail_floor_db",
  "long_ms",
  "long_k",
] as const;

export type SliceParamKey = (typeof SLICE_PARAMS)[number];

export type SliceParams = Pick<PrepareParams, SliceParamKey>;

export function pickSliceParams(params: PrepareParams): SliceParams {
  const out = {} as SliceParams;
  for (const key of SLICE_PARAMS) out[key] = params[key];
  return out;
}

const STORAGE_KEY = "nekono.settings.v1";

export interface StoredSettings {
  prepare: PrepareParams;
  play: PlayParams;
}

export function loadSettings(): StoredSettings {
  const settings: StoredSettings = {
    prepare: { ...DEFAULTS_PREPARE },
    play: { ...DEFAULTS_PLAY },
  };
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return settings;
    const data = JSON.parse(raw) as Partial<StoredSettings>;
    if (data.prepare) Object.assign(settings.prepare, sanitize("prepare", data.prepare));
    if (data.play) Object.assign(settings.play, sanitize("play", data.play));
  } catch {
    // ignore broken local settings
  }
  return settings;
}

export function saveSettings(settings: StoredSettings): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(settings));
  } catch {
    // storage may be unavailable
  }
}

function sanitize<T extends object>(stage: "prepare" | "play", input: Partial<T>): Partial<T> {
  const defaults = (stage === "prepare" ? DEFAULTS_PREPARE : DEFAULTS_PLAY) as unknown as Record<string, unknown>;
  const out: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(input)) {
    if (!(key in defaults)) continue;
    const fallback = defaults[key];
    if (typeof fallback === "boolean") {
      if (typeof value === "boolean") out[key] = value;
    } else if (typeof fallback === "number") {
      const num = Number(value);
      if (Number.isFinite(num)) out[key] = num;
    } else if (typeof fallback === "string") {
      if (value === "cut" || value === "layer") out[key] = value;
    }
  }
  const validated = validateStage(stage, { ...defaults, ...out }) as Record<string, unknown>;
  for (const key of Object.keys(defaults)) {
    if (key in out) out[key] = validated[key];
    else delete out[key];
  }
  return out as Partial<T>;
}

export function validatePrepare(params: PrepareParams): PrepareParams {
  const p = { ...params };
  if (!(p.sr > 0)) throw new Error("prepare.sr harus > 0");
  if (p.cand_delta < 0) throw new Error("prepare.cand_delta harus >= 0");
  if (p.preroll_ms < 0) throw new Error("prepare.preroll_ms harus >= 0");
  if (p.min_slice_ms <= 0) throw new Error("prepare.min_slice_ms harus > 0");
  if (p.tail_db < 0) throw new Error("prepare.tail_db harus >= 0");
  if (p.long_ms < 0 || p.long_k < 0) throw new Error("prepare.long_ms dan long_k harus >= 0");
  return p;
}

export function validatePlay(params: PlayParams): PlayParams {
  const p = { ...params };
  if (p.policy !== "cut" && p.policy !== "layer") throw new Error("play.policy harus cut atau layer");
  if (p.max_voices < 1) throw new Error("play.max_voices harus >= 1");
  if (p.blocksize < 1) throw new Error("play.blocksize harus >= 1");
  for (const key of ["chord_window", "fade_in_ms", "xfade_ms", "release_ms", "tail_fade_ms", "min_hold_ms", "master_gain"] as const) {
    if (p[key] < 0) throw new Error(`play.${key} harus >= 0`);
  }
  if (p.master_gain > 1) throw new Error("play.master_gain harus <= 1");
  return p;
}

function validateStage(stage: "prepare" | "play", params: unknown): unknown {
  return stage === "prepare" ? validatePrepare(params as PrepareParams) : validatePlay(params as PlayParams);
}
