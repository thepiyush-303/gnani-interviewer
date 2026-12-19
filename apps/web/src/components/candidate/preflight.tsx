"use client";

import { Check, Headphones, Mic, Volume2, Wifi, X } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";

import type { CandidatePrefs, CandidateView } from "@interviewer/ts-client";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Switch } from "@/components/ui/switch";
import { api, call, errorMessage } from "@/lib/client";
import { cn } from "@/lib/utils";

type Check = "todo" | "ok" | "failed";
type Network = { rtt_ms: number; jitter_ms: number; failed: number; samples: number };

const PING_SAMPLES = 10;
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
  const [browser] = useState<Check>(() => (browserSupported() ? "ok" : "failed"));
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
  const ready = browser === "ok" && mic === "ok" && speaker === "ok" && net?.ok === true;

  return (
    <div className="flex flex-col gap-6">
      <Card>
        <CardHeader>
          <CardTitle className="text-heading">Check your device</CardTitle>
          <CardDescription>
            A quick check that the interview will work. Nothing is recorded here, and the interview hasn&apos;t started.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Row icon={<Check className="size-4" />} title="Browser" status={browser}>
            <p className="text-sm text-muted-foreground">
              {browser === "ok" ? "Your browser supports voice interviews." : "This browser can't run the interview. Try a recent Chrome, Edge, Firefox or Safari."}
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
