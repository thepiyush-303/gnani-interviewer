"use client";

import { Captions, CaptionsOff, Mic, MicOff, Pause, PhoneOff, Play, RotateCcw, Volume2, Wifi, WifiOff } from "lucide-react";
import {
  ConnectionQuality,
  Room,
  RoomEvent,
  Track,
  createLocalAudioTrack,
  type LocalAudioTrack,
  type Participant,
  type RemoteParticipant,
  type RemoteTrack,
} from "livekit-client";
import { useCallback, useEffect, useRef, useState } from "react";

import type { CandidateView } from "@interviewer/ts-client";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { ApiError, api, call, errorMessage } from "@/lib/client";
import { cn } from "@/lib/utils";

import { Proctor } from "./proctor";

/** Names shared with the voice worker (services/agent/.../worker.py). */
const RPC_REPEAT = "interview.repeat";
const RPC_END = "interview.end";
const RPC_HOLD = "interview.hold";
const RPC_RESUME = "interview.resume";
const RPC_MIC = "interview.mic";
/** No sound at all from the microphone for this long: it may be dead or switched off (CONV-18). */
const MIC_SILENT_AFTER_MS = 20_000;
/** Below this level the microphone is sending digital silence, not a quiet room. */
const MIC_DEAD_LEVEL = 0.00001;
/** Above this level while muted, the candidate is probably talking (matrix scenario 8). */
const MUTED_SPEECH_LEVEL = 0.02;
const CAPTION_TOPIC = "lk.transcription";

type AgentState = "connecting" | "initializing" | "idle" | "listening" | "thinking" | "speaking";
type Stage = "intro" | "warmup" | "questions" | "closing" | "ended";
type Progress = {
  stage: Stage;
  question: number;
  questions: number;
  durationS: number;
  clockStartedMs: number | null;
  speech: string;
  recording: boolean;
  hold: boolean;
};
type Failure = { title: string; body: string; retry: boolean };

const STATE_LABEL: Record<AgentState, string> = {
  connecting: "Connecting…",
  initializing: "Getting ready…",
  idle: "Listening",
  listening: "Listening",
  thinking: "Thinking…",
  speaking: "Speaking",
};

const QUALITY: Record<ConnectionQuality, { label: string; good: boolean }> = {
  [ConnectionQuality.Excellent]: { label: "Connection good", good: true },
  [ConnectionQuality.Good]: { label: "Connection good", good: true },
  [ConnectionQuality.Poor]: { label: "Connection weak", good: false },
  [ConnectionQuality.Lost]: { label: "Connection lost", good: false },
  [ConnectionQuality.Unknown]: { label: "Checking connection", good: true },
};

const RPC_ERRORS: Record<string, string> = {
  busy: "Wait until the interviewer finishes speaking, then try again.",
  nothing_to_repeat: "There's nothing to repeat yet.",
};

function joinFailure(error: unknown): Failure {
  if (error instanceof ApiError && error.code === "rooms_busy") {
    return {
      title: "All interview rooms are busy",
      body: "Too many interviews are running right now. Wait a minute, then try again. This doesn't use up an attempt.",
      retry: true,
    };
  }
  if (error instanceof ApiError && error.code === "voice_unavailable") {
    return {
      title: "The interview room can't be reached",
      body: "Our voice service isn't responding. Try again in a moment. This doesn't use up an attempt.",
      retry: true,
    };
  }
  return { title: "We couldn't open the interview room", body: errorMessage(error), retry: true };
}

function micFailure(error: unknown): Failure {
  const name = error instanceof Error ? error.name : "";
  if (name === "NotAllowedError" || name === "SecurityError") {
    return {
      title: "Microphone access is blocked",
      body: "Allow this site to use your microphone (usually in the address bar), then try again.",
      retry: true,
    };
  }
  return {
    title: "We can't use your microphone",
    body: "Check that a microphone is connected and not in use by another app, then try again.",
    retry: true,
  };
}

function readProgress(attributes: Readonly<Record<string, string>>): Progress | null {
  const stage = attributes["interview.stage"] as Stage | undefined;
  if (!stage) return null;
  const started = Number(attributes["interview.clock_started_ms"]);
  return {
    stage,
    question: Number(attributes["interview.question"] ?? 0),
    questions: Number(attributes["interview.questions"] ?? 0),
    durationS: Number(attributes["interview.duration_s"] ?? 0),
    clockStartedMs: Number.isFinite(started) && started > 0 ? started : null,
    speech: attributes["interview.speech"] ?? "",
    recording: attributes["interview.recording"] === "1",
    hold: attributes["interview.hold"] === "1",
  };
}

function isInterviewer(p: Participant): boolean {
  return p.isAgent || p.identity.startsWith("agent");
}

function clock(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
}

function stageLabel(progress: Progress | null): string {
  if (!progress || progress.stage === "intro") return "Introduction";
  if (progress.stage === "warmup") return "Warm-up";
  if (progress.stage === "questions") return `Question ${progress.question} of ${progress.questions}`;
  return "Wrapping up";
}

/**
 * The live voice interview (Phase 3a, decisions.md Q19). It asks for the microphone first, so a
 * refusal never opens a room. Then it gets a room pass from our API, joins the LiveKit room and
 * follows the AI interviewer's progress through its participant attributes.
 */
export function InterviewRoom({ token, view, onLeft }: { token: string; view: CandidateView; onLeft: () => void }) {
  const [attempt, setAttempt] = useState(0);
  const [failure, setFailure] = useState<Failure | null>(null);
  const [connected, setConnected] = useState(false);
  const [agentHere, setAgentHere] = useState(false);
  const [agentState, setAgentState] = useState<AgentState>("connecting");
  const [progress, setProgress] = useState<Progress | null>(null);
  const [caption, setCaption] = useState("");
  const [showCaptions, setShowCaptions] = useState(view.prefs.captions);
  const [muted, setMuted] = useState(false);
  const [quality, setQuality] = useState<ConnectionQuality>(ConnectionQuality.Unknown);
  const [reconnecting, setReconnecting] = useState(false);
  const [soundBlocked, setSoundBlocked] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [confirmEnd, setConfirmEnd] = useState(false);
  const [ending, setEnding] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const [micSilent, setMicSilent] = useState(false);
  const [mutedSpeaking, setMutedSpeaking] = useState(false);

  const roomRef = useRef<Room | null>(null);
  const micRef = useRef<LocalAudioTrack | null>(null);
  const agentRef = useRef<RemoteParticipant | null>(null);
  const audioBox = useRef<HTMLDivElement | null>(null);
  const orb = useRef<HTMLDivElement | null>(null);
  const micMeter = useRef<HTMLDivElement | null>(null);
  const mutedRef = useRef(false);
  const onLeftRef = useRef(onLeft);
  useEffect(() => {
    onLeftRef.current = onLeft;
  });

  // Join: microphone → room pass → LiveKit room. Runs again when the candidate presses "Try again".
  useEffect(() => {
    let cancelled = false;
    const room = new Room({ adaptiveStream: false, dynacast: false });
    roomRef.current = room;

    const follow = (p: Participant) => {
      if (!isInterviewer(p)) return;
      agentRef.current = p as RemoteParticipant;
      setAgentHere(true);
      const state = p.attributes["lk.agent.state"] as AgentState | undefined;
      if (state) setAgentState(state);
      const next = readProgress(p.attributes);
      if (next) setProgress(next);
    };

    room
      .on(RoomEvent.ParticipantConnected, follow)
      .on(RoomEvent.ParticipantAttributesChanged, (_changed, p) => follow(p))
      .on(RoomEvent.ParticipantDisconnected, (p) => {
        if (p === agentRef.current) {
          agentRef.current = null;
          setAgentHere(false);
        }
      })
      .on(RoomEvent.TrackSubscribed, (track: RemoteTrack) => {
        if (track.kind !== Track.Kind.Audio) return;
        const element = track.attach();
        audioBox.current?.appendChild(element);
      })
      .on(RoomEvent.TrackUnsubscribed, (track: RemoteTrack) => {
        track.detach().forEach((element) => element.remove());
      })
      .on(RoomEvent.AudioPlaybackStatusChanged, () => setSoundBlocked(!room.canPlaybackAudio))
      .on(RoomEvent.ConnectionQualityChanged, (q, p) => {
        if (p.identity === room.localParticipant.identity) setQuality(q);
      })
      .on(RoomEvent.Reconnecting, () => setReconnecting(true))
      .on(RoomEvent.Reconnected, () => setReconnecting(false))
      .on(RoomEvent.Disconnected, () => {
        if (!cancelled) onLeftRef.current();
      });

    // Captions: the worker streams the interviewer's words in step with its voice, one stream per line.
    room.registerTextStreamHandler(CAPTION_TOPIC, (reader, from) => {
      if (from.identity === room.localParticipant.identity) return;
      const sender = room.remoteParticipants.get(from.identity);
      if (sender && !isInterviewer(sender)) return;
      void (async () => {
        let text = "";
        setCaption("");
        for await (const delta of reader) {
          text += delta;
          setCaption(text);
        }
      })();
    });

    (async () => {
      let mic: LocalAudioTrack;
      try {
        mic = await createLocalAudioTrack({ echoCancellation: true, noiseSuppression: true, autoGainControl: true });
      } catch (e) {
        if (!cancelled) setFailure(micFailure(e));
        return;
      }
      if (cancelled) {
        mic.stop();
        return;
      }
      micRef.current = mic;
      try {
        const pass = await call(api.POST("/v1/candidate/join", { body: { token } }));
        if (cancelled) return;
        await room.connect(pass.url, pass.token, { autoSubscribe: true });
        if (cancelled) return;
        await room.localParticipant.publishTrack(mic, { source: Track.Source.Microphone });
        room.remoteParticipants.forEach(follow);
        setSoundBlocked(!room.canPlaybackAudio);
        setConnected(true);
      } catch (e) {
        if (cancelled) return;
        mic.stop();
        micRef.current = null;
        // Only leave if we got in: leaving a room the interviewer has joined ends the attempt.
        if (room.state !== "disconnected") {
          cancelled = true;
          await room.disconnect();
        }
        setFailure(joinFailure(e));
      }
    })();

    return () => {
      cancelled = true;
      room.unregisterTextStreamHandler(CAPTION_TOPIC);
      void room.disconnect();
      micRef.current?.stop();
      micRef.current = null;
      agentRef.current = null;
      roomRef.current = null;
    };
  }, [token, attempt]);

  // Voice levels drive the orb and the mic meter without re-rendering React on every frame.
  useEffect(() => {
    if (!connected) return;
    let frame = 0;
    const tick = () => {
      const agentLevel = agentRef.current?.audioLevel ?? 0;
      const micLevel = roomRef.current?.localParticipant.audioLevel ?? 0;
      orb.current?.style.setProperty("--level", String(Math.min(1, agentLevel * 2.5)));
      micMeter.current?.style.setProperty("--level", String(Math.min(1, micLevel * 3)));
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [connected]);

  // The clock.
  useEffect(() => {
    if (!progress?.clockStartedMs) return;
    const timer = window.setInterval(() => setNow(Date.now()), 500);
    return () => window.clearInterval(timer);
  }, [progress?.clockStartedMs]);

  // Mic check (CONV-18, matrix scenario 8): a copy of the raw microphone keeps sounding while
  // muted, so we can tell "no sound at all" (a dead or switched-off mic) from a quiet room, and
  // notice someone talking while muted.
  useEffect(() => {
    if (!connected) return;
    const source = micRef.current?.mediaStreamTrack;
    if (!source) return;
    const copy = source.clone();
    const audio = new AudioContext();
    const analyser = audio.createAnalyser();
    analyser.fftSize = 2048;
    audio.createMediaStreamSource(new MediaStream([copy])).connect(analyser);
    void audio.resume();
    const samples = new Float32Array(analyser.fftSize);
    let deadSince: number | null = null;
    let silentSent = false;
    let loudSince: number | null = null;
    let mutedSpeechUntil = 0;
    const timer = window.setInterval(() => {
      analyser.getFloatTimeDomainData(samples);
      let sum = 0;
      for (const s of samples) sum += s * s;
      const level = Math.sqrt(sum / samples.length);
      const at = Date.now();
      const muted = mutedRef.current;
      // A dead microphone: digital silence while unmuted.
      deadSince = !muted && level < MIC_DEAD_LEVEL ? (deadSince ?? at) : null;
      const silent = deadSince !== null && at - deadSince >= MIC_SILENT_AFTER_MS;
      if (silent !== silentSent) {
        silentSent = silent;
        setMicSilent(silent);
        const agent = agentRef.current;
        const room = roomRef.current;
        if (agent && room) {
          void room.localParticipant
            .performRpc({ destinationIdentity: agent.identity, method: RPC_MIC, payload: silent ? "silent" : "ok" })
            .catch(() => undefined);
        }
      }
      // Talking while muted: loud for 0.4 s; the banner stays a few seconds after.
      loudSince = muted && level > MUTED_SPEECH_LEVEL ? (loudSince ?? at) : null;
      if (loudSince !== null && at - loudSince >= 400) mutedSpeechUntil = at + 4000;
      setMutedSpeaking(muted && at < mutedSpeechUntil);
    }, 100);
    return () => {
      window.clearInterval(timer);
      copy.stop();
      void audio.close();
    };
  }, [connected]);

  // Warn before closing the tab mid-interview: leaving ends the attempt.
  useEffect(() => {
    if (!connected || progress?.stage === "ended") return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [connected, progress?.stage]);

  const ask = useCallback(async (method: string): Promise<boolean> => {
    const room = roomRef.current;
    const agent = agentRef.current;
    if (!room || !agent) {
      setNotice("The interviewer hasn't joined yet.");
      return false;
    }
    try {
      const reply = JSON.parse(await room.localParticipant.performRpc({ destinationIdentity: agent.identity, method, payload: "" })) as {
        ok: boolean;
        error?: string;
      };
      if (!reply.ok) setNotice(RPC_ERRORS[reply.error ?? ""] ?? "That didn't work. Please try again.");
      return reply.ok;
    } catch {
      setNotice("That didn't reach the interviewer. Please try again.");
      return false;
    }
  }, []);

  async function toggleMute() {
    const mic = micRef.current;
    if (!mic) return;
    if (muted) await mic.unmute();
    else await mic.mute();
    mutedRef.current = !muted;
    setMuted(!muted);
  }

  async function endInterview() {
    setEnding(true);
    const ok = await ask(RPC_END);
    setConfirmEnd(false);
    if (!ok) setEnding(false);
  }

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(null), 5000);
    return () => window.clearTimeout(timer);
  }, [notice]);

  if (failure) {
    return (
      <Card>
        <CardContent className="flex flex-col items-start gap-3">
          <h2 className="text-heading">{failure.title}</h2>
          <p className="text-sm text-subtle">{failure.body}</p>
          {failure.retry && (
            <Button
              onClick={() => {
                setFailure(null);
                setAttempt((n) => n + 1);
              }}
            >
              Try again
            </Button>
          )}
        </CardContent>
      </Card>
    );
  }

  const shownState: AgentState = connected && agentHere ? agentState : "connecting";
  const elapsedMs = progress?.clockStartedMs ? now - progress.clockStartedMs : 0;
  const durationMs = (progress?.durationS || (view.duration_min ?? 0) * 60) * 1000;
  const overTime = elapsedMs > durationMs;
  const speaking = shownState === "speaking";
  const ended = progress?.stage === "ended";
  const onHold = !!progress?.hold && !ended;
  const q = QUALITY[quality];

  return (
    <>
      <Card className="overflow-hidden">
        <CardContent className="flex flex-col gap-6">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-col">
              <span className="text-micro uppercase tracking-wider text-muted-foreground">{stageLabel(progress)}</span>
              <span className={cn("font-mono text-2xl tabular-nums", overTime && "text-warning")} aria-label="Time used">
                {clock(elapsedMs)} <span className="text-base text-muted-foreground">/ {clock(durationMs)}</span>
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {progress?.recording && !ended && (
                <Badge variant="outline" className="gap-1.5" title="You agreed to recording when you gave consent.">
                  <span aria-hidden className="size-2 rounded-full bg-destructive motion-safe:animate-pulse" />
                  Recording
                </Badge>
              )}
              {progress?.speech === "fake" && <Badge variant="warning">Test mode: stand-in voice</Badge>}
              <Badge variant={reconnecting || !q.good ? "warning" : "outline"} className="gap-1">
                {reconnecting || quality === ConnectionQuality.Lost ? (
                  <WifiOff className="size-3.5" />
                ) : (
                  <Wifi className="size-3.5" />
                )}
                {reconnecting ? "Reconnecting…" : q.label}
              </Badge>
            </div>
          </div>

          {view.proctoring && (
            <Proctor
              token={token}
              roomRef={roomRef}
              agentRef={agentRef}
              agentHere={connected && agentHere}
              clockStartedMs={progress?.clockStartedMs ?? null}
              candidateTurn={
                connected &&
                agentHere &&
                !onHold &&
                (shownState === "listening" || shownState === "idle") &&
                (progress?.stage === "warmup" || progress?.stage === "questions")
              }
              ended={ended}
            />
          )}

          {progress?.speech === "fake" && (
            <p className="rounded-lg bg-warning/10 px-3 py-2 text-xs text-warning">
              Speech services aren&apos;t set up on this server, so the interviewer speaks as a soft tone and doesn&apos;t
              understand your words. Captions show what it says.
            </p>
          )}

          <div className="flex flex-col items-center gap-4 py-6">
            <div
              ref={orb}
              aria-hidden
              className={cn(
                "relative grid size-40 place-items-center rounded-full border border-border bg-aurora-wash transition-shadow duration-300 [--level:0]",
                speaking && "shadow-[0_0_80px_-10px_var(--signal)]",
              )}
            >
              <div
                className={cn(
                  "size-24 rounded-full bg-aurora transition-transform duration-100",
                  shownState === "thinking" && "animate-pulse",
                  (shownState === "connecting" || shownState === "initializing") && "opacity-40",
                )}
                style={{ transform: "scale(calc(0.85 + var(--level) * 0.35))" }}
              />
            </div>
            <p className="text-body-lg font-medium" role="status" aria-live="polite">
              {ended ? "Interview finished" : onHold && !speaking ? "On hold" : STATE_LABEL[shownState]}
            </p>
            {!ended && (shownState === "listening" || shownState === "idle") && (
              <p className="text-center text-sm text-muted-foreground">
                {muted
                  ? "You're muted. Unmute to answer."
                  : onHold
                    ? "Take the time you need. Say \u201cI\u2019m ready\u201d or press I\u2019m ready to continue."
                    : "Take your time. Pause when you've finished your answer."}
              </p>
            )}
            {mutedSpeaking && (
              <p role="alert" className="rounded-lg bg-warning/10 px-3 py-2 text-sm font-medium text-warning">
                You&apos;re muted, so the interviewer can&apos;t hear you. Press Unmute to answer.
              </p>
            )}
            {micSilent && !muted && (
              <p role="alert" className="max-w-md rounded-lg bg-warning/10 px-3 py-2 text-center text-sm text-warning">
                We can&apos;t hear any sound from your microphone. Check that it&apos;s connected, switched on and
                not muted on the device itself.
              </p>
            )}
          </div>

          {showCaptions && (
            <div className="min-h-20 rounded-xl border border-border bg-muted/40 px-4 py-3" aria-live="polite">
              <p className="text-micro uppercase tracking-wider text-muted-foreground">Captions</p>
              <p className="mt-1 text-body-lg">{caption || <span className="text-muted-foreground">…</span>}</p>
            </div>
          )}

          {soundBlocked && (
            <Button variant="secondary" onClick={() => void roomRef.current?.startAudio()} className="self-center">
              <Volume2 /> Turn on sound
            </Button>
          )}
          {notice && <p className="text-center text-sm text-warning">{notice}</p>}

          <div className="flex flex-wrap items-center justify-center gap-2 border-t border-border pt-5">
            <Button variant="outline" onClick={() => void toggleMute()} disabled={!connected || ended} aria-pressed={muted}>
              {muted ? <MicOff /> : <Mic />}
              {muted ? "Unmute" : "Mute"}
              <span className="ml-1 h-3 w-8 overflow-hidden rounded-full bg-muted" aria-hidden>
                <span
                  ref={micMeter}
                  className="block h-full origin-left bg-success transition-transform duration-75 [--level:0]"
                  style={{ transform: muted ? "scaleX(0)" : "scaleX(var(--level))" }}
                />
              </span>
            </Button>
            <Button variant="outline" onClick={() => void ask(RPC_REPEAT)} disabled={!connected || speaking || ended}>
              <RotateCcw /> Repeat question
            </Button>
            {onHold ? (
              <Button variant="outline" onClick={() => void ask(RPC_RESUME)} disabled={!connected}>
                <Play /> I&apos;m ready
              </Button>
            ) : (
              <Button
                variant="outline"
                onClick={() => void ask(RPC_HOLD)}
                disabled={!connected || ended || progress?.stage === "closing"}
              >
                <Pause /> I need a moment
              </Button>
            )}
            <Button variant="outline" onClick={() => setShowCaptions((on) => !on)} aria-pressed={showCaptions}>
              {showCaptions ? <CaptionsOff /> : <Captions />}
              {showCaptions ? "Hide captions" : "Show captions"}
            </Button>
            <Button variant="destructive" onClick={() => setConfirmEnd(true)} disabled={!connected || ended || ending}>
              <PhoneOff /> {ending ? "Ending…" : "End interview"}
            </Button>
          </div>
        </CardContent>
      </Card>
      <p className="text-center text-xs text-muted-foreground">
        Keep this page open until the interviewer says goodbye. Closing it or losing the connection ends this attempt.
      </p>
      <div ref={audioBox} hidden />

      <Dialog open={confirmEnd} onOpenChange={setConfirmEnd}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>End the interview now?</DialogTitle>
            <DialogDescription>
              The interviewer will say goodbye and the interview will finish. Your answers so far are kept. You can&apos;t
              continue this attempt afterwards.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirmEnd(false)} disabled={ending}>
              Keep going
            </Button>
            <Button variant="destructive" onClick={() => void endInterview()} disabled={ending}>
              {ending ? "Ending…" : "End interview"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
