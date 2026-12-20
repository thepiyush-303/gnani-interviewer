/**
 * Attention checks from the camera (decisions.md Q23, D71; DEMO_PLAN.md D3).
 *
 * Google's MediaPipe face model runs in the candidate's browser, so no video leaves it for
 * analysis. The model and its runtime are served from our own site (`make vision-model`).
 * From each frame we take a few numbers: how many faces, where the head points and where the
 * irises sit in the eyes. Calibration learns this candidate's "looking at the screen", which
 * matters for glasses, camera position and eye shape.
 *
 * Everything here produces notes for a person to check, never a score. Thresholds are rough
 * and deliberately lenient: looking away while thinking is normal.
 */

import type { FaceLandmarker as FaceLandmarkerType, NormalizedLandmark } from "@mediapipe/tasks-vision";

export type Sample = {
  faces: number;
  yaw: number;
  pitch: number;
  gazeX: number;
  gazeY: number;
  /** Gap between the inner lips, relative to the eye span (so distance doesn't matter). */
  mouthOpen: number;
};
export type Baseline = { yaw: number; pitch: number; gazeX: number; gazeY: number };

const BASE = "/mediapipe";

/** How far from the candidate's own baseline counts as "not looking at the screen". */
export const AWAY = { yaw: 0.22, pitch: 0.2, gazeX: 0.2, gazeY: 0.3 };

// Face mesh points (MediaPipe's 478-point model).
const NOSE = 1;
const R_OUT = 33;
const R_IN = 133;
const L_IN = 362;
const L_OUT = 263;
const R_IRIS = 468;
const L_IRIS = 473;
const R_TOP = 159;
const R_BOTTOM = 145;
const L_TOP = 386;
const L_BOTTOM = 374;
const LIP_TOP = 13;
const LIP_BOTTOM = 14;

/** Below this the lips count as closed. Speech opens them well past it within a second. */
export const LIPS_CLOSED = 0.06;

function ratio(value: number, a: number, b: number): number {
  const lo = Math.min(a, b);
  const span = Math.abs(a - b);
  return span < 1e-6 ? 0.5 : (value - lo) / span;
}

function measure(points: NormalizedLandmark[]): Omit<Sample, "faces"> {
  const p = (i: number) => points[i];
  const eyeSpan = Math.abs(p(R_OUT).x - p(L_OUT).x) || 1e-6;
  const midX = (p(R_OUT).x + p(L_OUT).x) / 2;
  const midY = (p(R_OUT).y + p(L_OUT).y) / 2;
  const gazeX = (ratio(p(R_IRIS).x, p(R_OUT).x, p(R_IN).x) + ratio(p(L_IRIS).x, p(L_IN).x, p(L_OUT).x)) / 2;
  const gazeY = (ratio(p(R_IRIS).y, p(R_TOP).y, p(R_BOTTOM).y) + ratio(p(L_IRIS).y, p(L_TOP).y, p(L_BOTTOM).y)) / 2;
  return {
    yaw: (p(NOSE).x - midX) / eyeSpan,
    pitch: (p(NOSE).y - midY) / eyeSpan,
    gazeX,
    gazeY,
    mouthOpen: Math.abs(p(LIP_BOTTOM).y - p(LIP_TOP).y) / eyeSpan,
  };
}

function hasWebGL2(): boolean {
  try {
    return !!document.createElement("canvas").getContext("webgl2");
  } catch {
    return false;
  }
}

/**
 * MediaPipe's WebAssembly writes its routine start-up lines ("INFO: Created TensorFlow Lite
 * delegate…", "W0000 …", "I0000 …") to console.error. They aren't errors, but the Next.js
 * development overlay shows every console.error as one. Send just those lines to console.debug.
 */
let quieted = false;
function quietMediapipeLogs() {
  if (quieted) return;
  quieted = true;
  const original = console.error.bind(console);
  const routine = /^(INFO:|[IW]\d{4} |Graph |GL version|OpenGL|Successfully)/;
  console.error = (...args: unknown[]) => {
    if (typeof args[0] === "string" && routine.test(args[0])) console.debug(...args);
    else original(...args);
  };
}

export class AttentionTracker {
  private constructor(private landmarker: FaceLandmarkerType) {}

  /** Null when the model isn't installed or the browser can't run it: proctoring carries on without it. */
  static async create(): Promise<AttentionTracker | null> {
    try {
      const { FaceLandmarker, FilesetResolver } = await import("@mediapipe/tasks-vision");
      const fileset = await FilesetResolver.forVisionTasks(BASE);
      quietMediapipeLogs();
      // The GPU is faster, but some browsers have no WebGL (graphics acceleration off, or the
      // graphics card blocked). Creating can "succeed" and still fail on the first frame, so
      // each option is tried on a blank test frame before it is trusted.
      const delegates: ("GPU" | "CPU")[] = hasWebGL2() ? ["GPU", "CPU"] : ["CPU"];
      const probe = document.createElement("canvas");
      probe.width = probe.height = 64;
      probe.getContext("2d")?.fillRect(0, 0, 64, 64);
      for (const delegate of delegates) {
        let landmarker: FaceLandmarkerType | null = null;
        try {
          landmarker = await FaceLandmarker.createFromOptions(fileset, {
            baseOptions: { modelAssetPath: `${BASE}/face_landmarker.task`, delegate },
            runningMode: "VIDEO",
            numFaces: 3,
          });
          landmarker.detectForVideo(probe, performance.now());
          return new AttentionTracker(landmarker);
        } catch {
          try {
            landmarker?.close();
          } catch {
            // already unusable
          }
        }
      }
      return null;
    } catch {
      return null;
    }
  }

  /** True once the model has failed on a frame: the checks stop instead of crashing the page. */
  broken = false;

  sample(video: HTMLVideoElement): Sample | null {
    if (this.broken || video.readyState < 2 || video.videoWidth === 0) return null;
    let result;
    try {
      result = this.landmarker.detectForVideo(video, performance.now());
    } catch {
      this.broken = true;
      return null;
    }
    const faces = result.faceLandmarks.length;
    if (faces === 0) return { faces: 0, yaw: 0, pitch: 0, gazeX: 0.5, gazeY: 0.5, mouthOpen: 0 };
    return { faces, ...measure(result.faceLandmarks[0]) };
  }

  close() {
    try {
      this.landmarker.close();
    } catch {
      // nothing left to free
    }
  }
}

function median(values: number[]): number {
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.floor(sorted.length / 2)] ?? 0;
}

export function baselineFrom(samples: Sample[]): Baseline | null {
  const seen = samples.filter((s) => s.faces === 1);
  if (seen.length < 8) return null;
  return {
    yaw: median(seen.map((s) => s.yaw)),
    pitch: median(seen.map((s) => s.pitch)),
    gazeX: median(seen.map((s) => s.gazeX)),
    gazeY: median(seen.map((s) => s.gazeY)),
  };
}

export function lookingAway(s: Sample, b: Baseline): string | null {
  if (s.faces === 0) return null;
  const dx = s.yaw - b.yaw + (s.gazeX - b.gazeX) * 0.8;
  if (Math.abs(s.yaw - b.yaw) > AWAY.yaw || Math.abs(s.gazeX - b.gazeX) > AWAY.gazeX) return dx > 0 ? "side" : "other side";
  if (s.pitch - b.pitch > AWAY.pitch || s.gazeY - b.gazeY > AWAY.gazeY) return "down";
  if (b.pitch - s.pitch > AWAY.pitch) return "up";
  return null;
}

/**
 * Reading shows as the eyes drifting slowly across a line, then jumping back to the start of
 * the next one. This counts those jumps; several in a row, the same way, while the candidate is
 * speaking, is "possible reading". A weak signal, by design.
 */
export class ReadingDetector {
  private points: { t: number; x: number }[] = [];
  private returns: { t: number; dir: number }[] = [];
  private lastReturn = 0;

  /** Feed the horizontal gaze; returns how many same-direction line returns in the last 12 s. */
  add(t: number, x: number): number {
    const smooth = this.points.length ? this.points[this.points.length - 1].x * 0.4 + x * 0.6 : x;
    this.points.push({ t, x: smooth });
    this.points = this.points.filter((p) => t - p.t <= 4000);
    this.returns = this.returns.filter((r) => t - r.t <= 12_000);
    const recent = this.points.filter((p) => t - p.t <= 300);
    if (recent.length >= 2 && t - this.lastReturn > 600) {
      const jump = smooth - recent[0].x;
      const before = this.points.filter((p) => p.t < recent[0].t && recent[0].t - p.t <= 3000);
      if (Math.abs(jump) >= 0.08 && before.length >= 4) {
        const drift = recent[0].x - before[0].x;
        const span = recent[0].t - before[0].t;
        // A slow drift (at least 0.6 s) one way, then a fast jump back the other way.
        if (span >= 600 && Math.abs(drift) >= 0.05 && Math.sign(drift) === -Math.sign(jump)) {
          this.returns.push({ t, dir: Math.sign(jump) });
          this.lastReturn = t;
        }
      }
    }
    if (this.returns.length === 0) return 0;
    const dir = this.returns[this.returns.length - 1].dir;
    return this.returns.filter((r) => r.dir === dir).length;
  }

  reset() {
    this.points = [];
    this.returns = [];
  }
}
