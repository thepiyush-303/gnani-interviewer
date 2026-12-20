"use client";

import { Camera, Check, Eye, Headphones, Mic, ScreenShare, Volume2, Wifi, X } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";

import type { CandidatePrefs, CandidateView } from "@interviewer/ts-client";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Switch } from "@/components/ui/switch";
import { api, call, errorMessage } from "@/lib/client";
import { AttentionTracker, baselineFrom, type Sample } from "@/lib/proctor/attention";
import { ScreenChoiceError, extendedDisplay, openCamera, openScreen, proctorSupported, saveBaseline } from "@/lib/proctor/media";
import { cn } from "@/lib/utils";

type Check = "todo" | "ok" | "failed";
type Network = { rtt_ms: number; jitter_ms: number; failed: number; samples: number };

const PING_SAMPLES = 10;
const CALIBRATION_MS = 3000;
/** The mic level (0-1) that counts as "we can hear you". */
const HEARD = 0.08;

function browserSupported(): boolean {
  return (
    typeof window !== "undefined" &&
    !!navigator.mediaDevices?.getUserMedia &&
    typeof window.AudioContext === "function" &&
    typeof window.WebSocket === "function"
  );
}

/** Times small requests to our server, as a stand-in for voice delay (Q18 technical notes). */
async function measureNetwork(): Promise<Network> {
  const times: number[] = [];
  let failed = 0;
  for (let i = 0; i < PING_SAMPLES; i++) {
    const started = performance.now();
    try {
      const reply = await fetch(`/api/v1/candidate/ping?n=${i}`, { cache: "no-store" });
      if (!reply.ok) throw new Error();
      times.push(performance.now() - started);
    } catch {
      failed++;
    }
  }
  if (times.length === 0) return { rtt_ms: 0, jitter_ms: 0, failed, samples: PING_SAMPLES };
  const sorted = [...times].sort((a, b) => a - b);
  const median = sorted[Math.floor(sorted.length / 2)];
  const jitter = times.slice(1).reduce((sum, t, i) => sum + Math.abs(t - times[i]), 0) / Math.max(1, times.length - 1);
  return { rtt_ms: Math.round(median * 10) / 10, jitter_ms: Math.round(jitter * 10) / 10, failed, samples: PING_SAMPLES };
}

function networkVerdict(n: Network): { label: string; ok: boolean } {
  if (n.failed > PING_SAMPLES / 2) return { label: "Your connection dropped most requests", ok: false };
  if (n.rtt_ms > 600 || n.failed > 1) return { label: "Weak: the interview may lag. A steadier connection helps.", ok: true };
  if (n.rtt_ms > 250 || n.jitter_ms > 80) return { label: "OK", ok: true };
  return { label: "Good", ok: true };
}

/** One beep, made in the browser (D42). Phase 3 swaps it for a sample of the AI's voice. */
function playTone(context: AudioContext): Promise<void> {
  return new Promise((resolve) => {
    const oscillator = context.createOscillator();
    const gain = context.createGain();
    oscillator.frequency.value = 523.25;
    gain.gain.setValueAtTime(0, context.currentTime);
    gain.gain.linearRampToValueAtTime(0.25, context.currentTime + 0.05);
    gain.gain.setValueAtTime(0.25, context.currentTime + 1.1);
    gain.gain.linearRampToValueAtTime(0, context.currentTime + 1.2);
    oscillator.connect(gain).connect(context.destination);
    oscillator.onended = () => resolve();
    oscillator.start();
    oscillator.stop(context.currentTime + 1.25);
  });
}

function Row({ icon, title, status, children }: { icon: ReactNode; title: string; status: Check; children: ReactNode }) {
  return (
    <div className="flex gap-4 border-t border-border py-4 first:border-t-0 first:pt-0">
      <div
        className={cn(
          "flex size-9 shrink-0 items-center justify-center rounded-full",
          status === "ok" ? "bg-success/15 text-success" : status === "failed" ? "bg-destructive/15 text-destructive" : "bg-muted text-muted-foreground",
        )}
      >
        {status === "ok" ? <Check className="size-4" /> : status === "failed" ? <X className="size-4" /> : icon}
      </div>
      <div className="flex min-w-0 flex-1 flex-col gap-2">
        <div className="font-medium">{title}</div>
        {children}
      </div>
    </div>
  );
}

/**
 * Pre-flight (idea.md CAN-04, Q7). Shown only after consent, so the microphone is
 * never asked for before it. Nothing is recorded or sent except the results.
 */
export function Preflight({ token, view, onDone }: { token: string; view: CandidateView; onDone: (view: CandidateView) => void }) {
  const proctored = view.proctoring;
  const [browser] = useState<Check>(() => (browserSupported() && (!proctored || proctorSupported()) ? "ok" : "failed"));
  const [camera, setCamera] = useState<Check>("todo");
  const [cameraError, setCameraError] = useState<string | null>(null);
  const [screen, setScreen] = useState<Check>("todo");
  const [screenError, setScreenError] = useState<string | null>(null);
  const [extended, setExtended] = useState<boolean | null>(null);
  const [calibration, setCalibration] = useState<Check | "running" | "unavailable">("todo");
  const [agreed, setAgreed] = useState(false);
  const preview = useRef<HTMLVideoElement | null>(null);
  const [mic, setMic] = useState<Check>("todo");
  const [micError, setMicError] = useState<string | null>(null);
  const [level, setLevel] = useState(0);
  const [listening, setListening] = useState(false);
  const [speaker, setSpeaker] = useState<Check | "playing" | "asking">("todo");
  const [network, setNetwork] = useState<Network | null>(null);
  const [headphones, setHeadphones] = useState<boolean | null>(null);
  const [prefs, setPrefs] = useState<CandidatePrefs>({
    captions: view.prefs.captions ?? true,
    slower_speech: view.prefs.slower_speech ?? false,
    extra_thinking_time: view.prefs.extra_thinking_time ?? false,
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const audio = useRef<{ context: AudioContext; stream?: MediaStream; frame?: number } | null>(null);

  const context = () => {
    audio.current ??= { context: new AudioContext() };
    return audio.current.context;
  };

  useEffect(() => {
    let cancelled = false;
    void measureNetwork().then((n) => !cancelled && setNetwork(n));
    return () => {
      cancelled = true;
      const a = audio.current;
      if (a?.frame) cancelAnimationFrame(a.frame);
      a?.stream?.getTracks().forEach((t) => t.stop());
      void a?.context.close();
    };
  }, []);

  async function testMic() {
    setMicError(null);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
      const ctx = context();
      await ctx.resume();
      audio.current!.stream?.getTracks().forEach((t) => t.stop());
      audio.current!.stream = stream;
      setListening(true);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 1024;
      ctx.createMediaStreamSource(stream).connect(analyser);
      const samples = new Float32Array(analyser.fftSize);
      const tick = () => {
        analyser.getFloatTimeDomainData(samples);
        const rms = Math.sqrt(samples.reduce((sum, x) => sum + x * x, 0) / samples.length);
        const value = Math.min(1, rms * 4);
        setLevel(value);
        if (value >= HEARD) setMic("ok");
        audio.current!.frame = requestAnimationFrame(tick);
      };
      tick();
    } catch (e) {
      setListening(false);
      setMic("failed");
      setMicError(
        e instanceof DOMException && e.name === "NotAllowedError"
          ? "The browser blocked the microphone. Allow it in the address bar, then try again."
          : "No microphone was found. Plug one in, or try another browser.",
      );
    }
  }

  async function testSpeaker() {
    setSpeaker("playing");
    const ctx = context();
    await ctx.resume();
    await playTone(ctx);
    setSpeaker("asking");
  }

  async function testCamera() {
    setCameraError(null);
    try {
      const stream = await openCamera();
      if (preview.current) preview.current.srcObject = stream;
      setCamera("ok");
    } catch (e) {
      setCamera("failed");
      setCameraError(
        e instanceof DOMException && e.name === "NotAllowedError"
          ? "The browser blocked the camera. Allow it in the address bar, then try again."
          : "No camera was found, or another app is using it.",
      );
    }
  }

  async function shareScreen() {
    setScreenError(null);
    try {
      await openScreen();
      setScreen("ok");
      setExtended(extendedDisplay());
    } catch (e) {
      setScreen("failed");
      setScreenError(
        e instanceof ScreenChoiceError
          ? "Please choose \u201cEntire screen\u201d in the sharing window, not a window or a tab."
          : "Screen sharing was cancelled or blocked. Try again and choose your entire screen.",
      );
    }
  }

  async function calibrate() {
    const video = preview.current;
    if (!video) return;
    setCalibration("running");
    const tracker = await AttentionTracker.create();
    if (!tracker) {
      saveBaseline(null);
      setCalibration("unavailable");
      return;
    }
    const samples: Sample[] = [];
    const until = performance.now() + CALIBRATION_MS;
    while (performance.now() < until) {
      const sample = tracker.sample(video);
      if (sample) samples.push(sample);
      await new Promise((r) => setTimeout(r, 100));
    }
    tracker.close();
    if (tracker.broken) {
      saveBaseline(null);
      setCalibration("unavailable");
      return;
    }
    const baseline = baselineFrom(samples);
    saveBaseline(baseline);
    setCalibration(baseline ? "ok" : "failed");
  }

  async function finish() {
    if (!network) return;
    setBusy(true);
    setError(null);
    try {
      const next = await call(
        api.POST("/v1/candidate/preflight", {
          body: {
            token,
            browser_ok: browser === "ok",
            mic_ok: mic === "ok",
            speaker_ok: speaker === "ok",
            network,
            headphones,
            prefs,
            proctoring: proctored
              ? {
                  camera_ok: camera === "ok",
                  screen_ok: screen === "ok",
                  display_surface: screen === "ok" ? "monitor" : null,
                  extended_display: extended,
                  calibrated: calibration === "ok",
                  agreed,
                }
              : null,
          },
        }),
      );
      const a = audio.current;
      if (a?.frame) cancelAnimationFrame(a.frame);
      a?.stream?.getTracks().forEach((t) => t.stop());
      onDone(next);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  const net = network ? networkVerdict(network) : null;
  const proctorReady =
    !proctored || (camera === "ok" && screen === "ok" && (calibration === "ok" || calibration === "unavailable") && agreed);
  const ready = browser === "ok" && mic === "ok" && speaker === "ok" && net?.ok === true && proctorReady;

  return (
    <div className="flex flex-col gap-6">
      <Card>
        <CardHeader>
          <CardTitle className="text-heading">Check your device</CardTitle>
          <CardDescription>
            A quick check that the interview will work. Nothing is recorded here, and the interview hasn&apos;t started.
            {proctored && " This interview uses your camera and screen, so those are checked too."}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Row icon={<Check className="size-4" />} title="Browser" status={browser}>
            <p className="text-sm text-muted-foreground">
              {browser === "ok"
                ? "Your browser supports this interview."
                : proctored
                  ? "This interview needs Chrome or Edge on a computer, for full screen and screen sharing."
                  : "This browser can't run the interview. Try a recent Chrome, Edge, Firefox or Safari."}
            </p>
          </Row>
          <Row icon={<Mic className="size-4" />} title="Microphone" status={mic}>
            {mic === "todo" && !listening && (
              <div>
                <Button variant="outline" size="sm" onClick={() => void testMic()}>
                  Test my microphone
                </Button>
                <p className="mt-2 text-xs text-muted-foreground">Your browser will ask to use the microphone.</p>
              </div>
            )}
            {(mic === "ok" || listening) && mic !== "failed" && (
              <div className="flex flex-col gap-1.5">
                <div className="h-2 w-full overflow-hidden rounded-full bg-muted" role="meter" aria-label="Microphone level" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(level * 100)}>
                  <div className="h-full rounded-full bg-success transition-[width] duration-75" style={{ width: `${Math.round(level * 100)}%` }} />
                </div>
                <p className="text-sm text-muted-foreground">{mic === "ok" ? "We can hear you." : "Say a few words. The bar should move."}</p>
              </div>
            )}
            {micError && (
              <div className="flex flex-col items-start gap-2">
                <p className="text-sm text-destructive">{micError}</p>
                <Button variant="outline" size="sm" onClick={() => void testMic()}>
                  Try again
                </Button>
              </div>
            )}
          </Row>
          <Row icon={<Volume2 className="size-4" />} title="Speaker" status={speaker === "ok" || speaker === "failed" ? speaker : "todo"}>
            {(speaker === "todo" || speaker === "failed") && (
              <div className="flex flex-col items-start gap-2">
                {speaker === "failed" && <p className="text-sm text-destructive">Turn up the volume or plug in headphones, then play it again.</p>}
                <Button variant="outline" size="sm" onClick={() => void testSpeaker()}>
                  Play a test sound
                </Button>
              </div>
            )}
            {speaker === "playing" && <p className="text-sm text-muted-foreground">Playing…</p>}
            {speaker === "asking" && (
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-sm">Did you hear it?</span>
                <Button size="sm" onClick={() => setSpeaker("ok")}>
                  Yes
                </Button>
                <Button size="sm" variant="outline" onClick={() => setSpeaker("failed")}>
                  No
                </Button>
              </div>
            )}
            {speaker === "ok" && <p className="text-sm text-muted-foreground">Sound works.</p>}
          </Row>
          <Row icon={<Wifi className="size-4" />} title="Connection" status={!net ? "todo" : net.ok ? "ok" : "failed"}>
            {!network ? (
              <p className="text-sm text-muted-foreground">Checking…</p>
            ) : (
              <div className="flex flex-col items-start gap-2">
                <p className="text-sm">
                  {net!.label}
                  <span className="ml-2 text-xs text-muted-foreground">
                    delay {Math.round(network.rtt_ms)} ms · variation {Math.round(network.jitter_ms)} ms
                  </span>
                </p>
                {!net!.ok && (
                  <Button variant="outline" size="sm" onClick={() => { setNetwork(null); void measureNetwork().then(setNetwork); }}>
                    Check again
                  </Button>
                )}
              </div>
            )}
          </Row>
          {proctored && (
            <>
              <Row icon={<Camera className="size-4" />} title="Camera" status={camera}>
                <video
                  ref={preview}
                  autoPlay
                  muted
                  playsInline
                  aria-label="Your camera"
                  className={cn("h-36 w-64 rounded-xl border border-border bg-muted object-cover [transform:scaleX(-1)]", camera !== "ok" && "hidden")}
                />
                {camera !== "ok" && (
                  <div className="flex flex-col items-start gap-2">
                    {cameraError && <p className="text-sm text-destructive">{cameraError}</p>}
                    <Button variant="outline" size="sm" onClick={() => void testCamera()}>
                      Turn on my camera
                    </Button>
                    <p className="text-xs text-muted-foreground">Your camera is recorded during the interview.</p>
                  </div>
                )}
              </Row>
              <Row icon={<ScreenShare className="size-4" />} title="Screen sharing" status={screen}>
                {screen === "ok" ? (
                  <p className="text-sm text-muted-foreground">You&apos;re sharing your entire screen.</p>
                ) : (
                  <div className="flex flex-col items-start gap-2">
                    {screenError && <p className="text-sm text-destructive">{screenError}</p>}
                    <Button variant="outline" size="sm" onClick={() => void shareScreen()}>
                      Share my entire screen
                    </Button>
                    <p className="text-xs text-muted-foreground">
                      Choose &ldquo;Entire screen&rdquo;. Your screen is recorded during the interview, so close anything private
                      first.
                    </p>
                  </div>
                )}
                {extended && (
                  <p className="text-sm text-warning">
                    More than one display is connected. Please disconnect extra displays: only the shared screen is recorded.
                  </p>
                )}
              </Row>
              <Row
                icon={<Eye className="size-4" />}
                title="Attention check"
                status={calibration === "ok" || calibration === "unavailable" ? "ok" : calibration === "failed" ? "failed" : "todo"}
              >
                {calibration === "running" ? (
                  <div className="flex items-center gap-3">
                    <span className="size-4 animate-pulse rounded-full bg-signal" aria-hidden />
                    <p className="text-sm">Look at the centre of your screen…</p>
                  </div>
                ) : calibration === "ok" ? (
                  <p className="text-sm text-muted-foreground">Done. We know where you look when you face the screen.</p>
                ) : calibration === "unavailable" ? (
                  <p className="text-sm text-muted-foreground">The attention check isn&apos;t available here. You can continue.</p>
                ) : (
                  <div className="flex flex-col items-start gap-2">
                    {calibration === "failed" && (
                      <p className="text-sm text-destructive">We couldn&apos;t see your face clearly. Face the camera in good light and try again.</p>
                    )}
                    <Button variant="outline" size="sm" disabled={camera !== "ok"} onClick={() => void calibrate()}>
                      Start (3 seconds)
                    </Button>
                    <p className="text-xs text-muted-foreground">
                      Look at the centre of your screen for 3 seconds. This runs in your browser; no video is sent for it.
                    </p>
                  </div>
                )}
              </Row>
              <div className="flex items-start gap-3 border-t border-border py-4">
                <Checkbox id="proctor-agree" checked={agreed} onCheckedChange={(on) => setAgreed(on === true)} className="mt-0.5" />
                <label htmlFor="proctor-agree" className="text-sm">
                  I agree that my camera and my entire screen are recorded during the interview, and that the AI notes when I
                  leave the window, look away for long stretches or seem to read. A person checks these notes; they never
                  change my score on their own.
                </label>
              </div>
            </>
          )}
          <Row icon={<Headphones className="size-4" />} title="Headphones (recommended)" status={headphones ? "ok" : "todo"}>
            <p className="text-sm text-muted-foreground">Headphones stop the AI from hearing itself. Are you using them?</p>
            <div className="flex gap-2">
              <Button size="sm" variant={headphones === true ? "default" : "outline"} onClick={() => setHeadphones(true)}>
                Yes
              </Button>
              <Button size="sm" variant={headphones === false ? "default" : "outline"} onClick={() => setHeadphones(false)}>
                No
              </Button>
            </div>
          </Row>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Your settings</CardTitle>
          <CardDescription>Turn on whatever helps. You don&apos;t need to give a reason, and nobody assessing you sees these.</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          {(
            [
              ["captions", "Captions of what the AI says"],
              ["slower_speech", "Slower AI speech"],
              ["extra_thinking_time", "Extra thinking time: the AI waits longer before deciding you've finished"],
            ] as const
          ).map(([key, label]) => (
            <label key={key} className="flex items-center gap-3 text-sm">
              <Switch checked={prefs[key] ?? false} onCheckedChange={(on) => setPrefs((p) => ({ ...p, [key]: on }))} />
              {label}
            </label>
          ))}
          <ul className="mt-2 list-inside list-disc text-sm text-muted-foreground">
            <li>Find a quiet room, and close other apps that use the microphone.</li>
          </ul>
        </CardContent>
      </Card>

      {error && <p className="text-sm text-destructive">{error}</p>}
      <div className="flex justify-end">
        <Button size="lg" disabled={!ready || busy} onClick={() => void finish()}>
          {busy ? "Saving…" : "Continue"}
        </Button>
      </div>
    </div>
  );
}
