/**
 * Camera and screen for proctored interviews (decisions.md Q23, D71, D74, D75).
 *
 * The device check opens both and keeps them here, so the interview room can use them without
 * asking again (a screen share can only be started by a click). After a page reload they're
 * gone, and the room asks the candidate to share again.
 */

import type { Baseline } from "./attention";

type Held = { camera: MediaStream | null; screen: MediaStream | null; baseline: Baseline | null };

export const held: Held = { camera: null, screen: null, baseline: null };

const BASELINE_KEY = "proctor.baseline";

export class ScreenChoiceError extends Error {
  constructor(public surface: string) {
    super("not the entire screen");
  }
}

/** Proctored interviews need screen sharing with a check of what was shared: desktop Chrome or Edge. */
export function proctorSupported(): boolean {
  if (typeof window === "undefined") return false;
  const nav = navigator as Navigator & { userAgentData?: { brands: { brand: string }[]; mobile: boolean } };
  const chromium = nav.userAgentData?.brands.some((b) => b.brand === "Chromium") ?? false;
  const mobile = nav.userAgentData?.mobile ?? /Mobi|Android/i.test(navigator.userAgent);
  return chromium && !mobile && typeof navigator.mediaDevices?.getDisplayMedia === "function" && typeof MediaRecorder === "function";
}

export function live(stream: MediaStream | null): boolean {
  return !!stream && stream.getVideoTracks().some((t) => t.readyState === "live");
}

export async function openCamera(): Promise<MediaStream> {
  if (live(held.camera)) return held.camera!;
  const stream = await navigator.mediaDevices.getUserMedia({
    video: { width: { ideal: 640 }, height: { ideal: 360 }, frameRate: { ideal: 15, max: 15 }, facingMode: "user" },
    audio: false,
  });
  held.camera = stream;
  return stream;
}

/** Asks for the entire screen; sharing a window or a tab is refused (stopped at once). */
export async function openScreen(): Promise<MediaStream> {
  if (live(held.screen)) return held.screen!;
  const options = {
    video: { displaySurface: "monitor", frameRate: { ideal: 5, max: 5 } },
    audio: false,
    monitorTypeSurfaces: "include",
    selfBrowserSurface: "exclude",
    surfaceSwitching: "exclude",
  } as DisplayMediaStreamOptions;
  const stream = await navigator.mediaDevices.getDisplayMedia(options);
  const track = stream.getVideoTracks()[0];
  const surface = (track?.getSettings() as MediaTrackSettings & { displaySurface?: string }).displaySurface ?? "unknown";
  if (surface !== "monitor") {
    stream.getTracks().forEach((t) => t.stop());
    throw new ScreenChoiceError(surface);
  }
  held.screen = stream;
  return stream;
}

/** More than one display attached (Chrome and Edge only; null where the browser doesn't say). */
export function extendedDisplay(): boolean | null {
  const screen = window.screen as Screen & { isExtended?: boolean };
  return typeof screen.isExtended === "boolean" ? screen.isExtended : null;
}

export function saveBaseline(baseline: Baseline | null) {
  held.baseline = baseline;
  if (baseline) sessionStorage.setItem(BASELINE_KEY, JSON.stringify(baseline));
}

export function loadBaseline(): Baseline | null {
  if (held.baseline) return held.baseline;
  try {
    const raw = sessionStorage.getItem(BASELINE_KEY);
    held.baseline = raw ? (JSON.parse(raw) as Baseline) : null;
  } catch {
    held.baseline = null;
  }
  return held.baseline;
}

export function stopAll() {
  held.camera?.getTracks().forEach((t) => t.stop());
  held.screen?.getTracks().forEach((t) => t.stop());
  held.camera = null;
  held.screen = null;
}
