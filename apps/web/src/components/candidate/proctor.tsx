"use client";

import { Camera, Eye, Maximize, MonitorUp, ScreenShare } from "lucide-react";
import { Track, type RemoteParticipant, type Room } from "livekit-client";
import { useCallback, useEffect, useRef, useState, type RefObject } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { api, call } from "@/lib/client";
import { AttentionTracker, LIPS_CLOSED, ReadingDetector, lookingAway, type Sample } from "@/lib/proctor/attention";
import { ScreenChoiceError, held, live, loadBaseline, openCamera, openScreen, stopAll } from "@/lib/proctor/media";
import { cn } from "@/lib/utils";

/** Shared with the voice worker (services/agent/.../worker.py): pause while the candidate is away. */
const RPC_AWAY = "interview.away";
/** Shared with the voice worker: say a warning out loud (decisions.md D78). */
const RPC_WARN = "interview.warn";
/** A window blur shorter than this is ignored (clicking a system pop-up, say). */
const BLUR_GRACE_MS = 800;
const CHUNK_MS = 5000;
const SAMPLE_MS = 125;
/** Strict thresholds (decisions.md D81): how long before the interviewer warns out loud. */
const THRESHOLD_MS = {
  face_missing: 2000,
  looking_away: 2500,
  multiple_faces: 1000,
  other_voice: 1000,
} as const;
type Warning = keyof typeof THRESHOLD_MS;
/** A spoken warning takes about this long; a lasting problem is warned again after it. */
const WARNING_PLAYS_MS = 4000;
/** Mic level (0–1, RMS) that counts as someone speaking. */
const VOICE_LEVEL = 0.03;
/** Short gaps between words still count as one stretch of speech. */
const VOICE_GAP_MS = 300;
/** After the AI speaks, its voice can still be in the mic for a moment. */
const AGENT_ECHO_MS = 1000;
const READING_RETURNS = 3;
const READING_COOLDOWN_MS = 20_000;

type Violation = "tab" | "fullscreen" | "screen" | "camera";
type ProctorEvent = {
  type:
    | "focus_lost"
    | "fullscreen_exit"
    | "screen_share_stopped"
    | "camera_off"
    | "face_missing"
    | "multiple_faces"
    | "looking_away"
    | "possible_reading"
    | "other_voice";
  clock_ms: number | null;
  payload: Record<string, string | number | boolean | null>;
};

const EVENT_FOR: Record<Violation, ProctorEvent["type"]> = {
  tab: "focus_lost",
  fullscreen: "fullscreen_exit",
  screen: "screen_share_stopped",
  camera: "camera_off",
};

const MESSAGE: Record<Violation, { title: string; body: string }> = {
  tab: { title: "You left the interview window", body: "Please stay on this page for the whole interview." },
  fullscreen: { title: "The interview needs full screen", body: "Return to full screen to continue." },
  screen: { title: "Screen sharing stopped", body: "Share your entire screen again to continue." },
  camera: { title: "We can't see your camera", body: "Turn your camera back on to continue." },
};

const BANNER: Record<Warning, string> = {
  face_missing: "We can't see your face. Please face the camera.",
  looking_away: "Please keep your eyes on the screen while you answer.",
  multiple_faces: "Only you should be in view of the camera.",
  other_voice: "Another voice was heard. Please make sure you're alone.",
};

/**
 * How loud the candidate's own microphone is right now, measured in the browser (LiveKit's
 * "is speaking" flag lags by up to a second, too slow to compare with the lips).
 */
class VoiceMeter {
  private context: AudioContext | null = null;
  private analyser: AnalyserNode | null = null;
  private track: MediaStreamTrack | null = null;
  private data = new Float32Array(1024);

  /** True when the mic is above the speech level; connects to the mic the first time. */
  attach(room: Room | null): boolean {
    const track = room?.localParticipant.getTrackPublication(Track.Source.Microphone)?.track?.mediaStreamTrack ?? null;
    if (!track) return false;
    if (track !== this.track) {
      this.close();
      this.track = track;
      this.context = new AudioContext();
      this.analyser = this.context.createAnalyser();
      this.analyser.fftSize = 1024;
      this.context.createMediaStreamSource(new MediaStream([track])).connect(this.analyser);
    }
    if (!this.analyser) return false;
    this.analyser.getFloatTimeDomainData(this.data);
    let sum = 0;
    for (const v of this.data) sum += v * v;
    return Math.sqrt(sum / this.data.length) > VOICE_LEVEL;
  }

  close() {
    void this.context?.close().catch(() => undefined);
    this.context = null;
    this.analyser = null;
    this.track = null;
  }
}

async function sha256Hex(data: ArrayBuffer): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", data);
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

/** Records one stream in 5-second chunks and uploads each (decisions.md D74). */
function startRecorder(stream: MediaStream, kind: "camera" | "screen", take: number, token: string): MediaRecorder | null {
  const mimeType = ["video/webm;codecs=vp8", "video/webm"].find((t) => MediaRecorder.isTypeSupported(t));
  if (!mimeType) return null;
  const recorder = new MediaRecorder(new MediaStream(stream.getVideoTracks()), {
    mimeType,
    videoBitsPerSecond: kind === "camera" ? 350_000 : 250_000,
  });
  let seq = 0;
  let queue = Promise.resolve();
  recorder.ondataavailable = (event) => {
    if (!event.data.size) return;
    const n = seq++;
    const blob = event.data;
    queue = queue.then(async () => {
      const body = await blob.arrayBuffer();
      const hash = await sha256Hex(body);
      for (let attempt = 0; attempt < 3; attempt++) {
        try {
          const reply = await fetch(`/api/v1/candidate/media/${kind}/${take}/${n}?sha256=${hash}`, {
            method: "PUT",
            headers: { "content-type": "application/octet-stream", "x-candidate-token": token },
            body,
          });
          if (reply.ok || reply.status < 500) return;
        } catch {
          // try again below
        }
        await new Promise((r) => setTimeout(r, 1000 * (attempt + 1)));
      }
    });
  };
  recorder.start(CHUNK_MS);
  return recorder;
}

type Props = {
  token: string;
  roomRef: RefObject<Room | null>;
  agentRef: RefObject<RemoteParticipant | null>;
  agentHere: boolean;
  clockStartedMs: number | null;
  /** The candidate's turn to talk: looking away only counts then. */
  candidateTurn: boolean;
  ended: boolean;
};

/**
 * Proctoring in the interview room (decisions.md Q23, D71-D75): camera self-view, full screen,
 * entire-screen sharing, leaving the window, and the attention checks. Leaving pauses the
 * interview behind a blocking screen; it never ends it. Every note goes to the reviewer, never
 * into a score.
 */
export function Proctor({ token, roomRef, agentRef, agentHere, clockStartedMs, candidateTurn, ended }: Props) {
  const [violations, setViolations] = useState<Set<Violation>>(() => new Set());
  const [camera, setCamera] = useState<MediaStream | null>(() => (live(held.camera) ? held.camera : null));
  const [screen, setScreen] = useState<MediaStream | null>(() => (live(held.screen) ? held.screen : null));
  const [fixError, setFixError] = useState<string | null>(null);
  const [faceNote, setFaceNote] = useState<Warning | null>(null);
  const [attention, setAttention] = useState<"on" | "off" | "loading">("loading");
  const selfView = useRef<HTMLVideoElement | null>(null);
  const queue = useRef<ProctorEvent[]>([]);
  const started = useRef<Map<Violation, number>>(new Map());
  const sentAway = useRef(false);
  const clockRef = useRef(clockStartedMs);
  const turnRef = useRef(candidateTurn);
  useEffect(() => {
    clockRef.current = clockStartedMs;
    turnRef.current = candidateTurn;
  });

  const note = useCallback((event: ProctorEvent) => {
    queue.current.push(event);
  }, []);

  const sync = useCallback(() => setViolations(new Set(started.current.keys())), []);
  const begin = useCallback(
    (v: Violation) => {
      if (ended || started.current.has(v)) return;
      started.current.set(v, Date.now());
      sync();
    },
    [ended, sync],
  );
  const finish = useCallback(
    (v: Violation, reason?: string) => {
      const since = started.current.get(v);
      if (since === undefined) return;
      started.current.delete(v);
      const at = clockRef.current ? Math.max(0, since - clockRef.current) : null;
      note({ type: EVENT_FOR[v], clock_ms: at, payload: { duration_ms: Date.now() - since, ...(reason ? { reason } : {}) } });
      sync();
    },
    [note, sync],
  );

  // Send notes every few seconds.
  useEffect(() => {
    const flush = async () => {
      const events = queue.current.splice(0, 50);
      if (events.length === 0) return;
      try {
        await call(api.POST("/v1/candidate/proctor/events", { body: { token, events } }));
      } catch {
        queue.current.unshift(...events);
      }
    };
    const timer = window.setInterval(() => void flush(), 3000);
    return () => {
      window.clearInterval(timer);
      void flush();
    };
  }, [token]);

  // Tab hidden, window left (after a short grace), full screen left.
  useEffect(() => {
    if (ended) return;
    let blurTimer = 0;
    const onVisibility = () => (document.hidden ? begin("tab") : finish("tab", "tab_hidden"));
    const onBlur = () => {
      blurTimer = window.setTimeout(() => begin("tab"), BLUR_GRACE_MS);
    };
    const onFocus = () => {
      window.clearTimeout(blurTimer);
      if (!document.hidden) finish("tab", "window_blur");
    };
    const onFullscreen = () => (document.fullscreenElement ? finish("fullscreen") : begin("fullscreen"));
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("blur", onBlur);
    window.addEventListener("focus", onFocus);
    document.addEventListener("fullscreenchange", onFullscreen);
    if (!document.fullscreenElement) begin("fullscreen");
    return () => {
      window.clearTimeout(blurTimer);
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("blur", onBlur);
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("fullscreenchange", onFullscreen);
    };
  }, [begin, finish, ended]);

  // Camera and screen: missing or stopped means paused.
  useEffect(() => {
    if (ended) return;
    if (!live(camera)) begin("camera");
    if (!live(screen)) begin("screen");
    const tracks: [MediaStreamTrack | undefined, Violation][] = [
      [camera?.getVideoTracks()[0], "camera"],
      [screen?.getVideoTracks()[0], "screen"],
    ];
    const cleanups = tracks.map(([track, v]) => {
      if (!track) return () => undefined;
      const onEnded = () => begin(v);
      track.addEventListener("ended", onEnded);
      return () => track.removeEventListener("ended", onEnded);
    });
    return () => cleanups.forEach((c) => c());
  }, [camera, screen, begin, ended]);

  // Self-view.
  useEffect(() => {
    if (selfView.current) selfView.current.srcObject = camera;
  }, [camera]);

  // Tell the interviewer to pause or carry on (D72). Re-sent when the interviewer (re)joins.
  useEffect(() => {
    const away = violations.size > 0 && !ended;
    const room = roomRef.current;
    const agent = agentRef.current;
    if (!room || !agent || !agentHere || away === sentAway.current) return;
    sentAway.current = away;
    void room.localParticipant
      .performRpc({ destinationIdentity: agent.identity, method: RPC_AWAY, payload: away ? "away" : "back" })
      .catch(() => {
        sentAway.current = !away;
      });
  }, [violations, agentHere, ended, roomRef, agentRef]);

  // Recording: one take per stream, starting once the interview clock runs.
  useEffect(() => {
    if (!clockStartedMs || ended) return;
    const recorders: MediaRecorder[] = [];
    const take = Math.max(0, Date.now() - clockStartedMs);
    for (const [stream, kind] of [
      [camera, "camera"],
      [screen, "screen"],
    ] as const) {
      if (live(stream)) {
        const r = startRecorder(stream!, kind, take, token);
        if (r) recorders.push(r);
      }
    }
    return () => recorders.forEach((r) => r.state !== "inactive" && r.stop());
  }, [camera, screen, clockStartedMs, ended, token]);

  // Attention checks from the camera and mic. Each problem is a note for the reviewer and,
  // once it lasts past its threshold, a spoken warning from the interviewer (D78–D81).
  useEffect(() => {
    if (!camera || ended) return;
    const baseline = loadBaseline();
    let tracker: AttentionTracker | null = null;
    let stopped = false;
    let timer = 0;
    const reading = new ReadingDetector();
    const voice = new VoiceMeter();
    const since: Partial<Record<Warning, number>> = {};
    const warnedAt: Partial<Record<Warning, number>> = {};
    const warnings: Partial<Record<Warning, number>> = {};
    let awayWhere = "";
    let manyMax = 0;
    let lastReading = 0;
    let lastVoice = 0;
    let lastAgentVoice = 0;
    const video = document.createElement("video");
    video.muted = true;
    video.playsInline = true;
    video.srcObject = camera;
    void video.play().catch(() => undefined);

    const at = (t: number) => (clockRef.current ? Math.max(0, t - clockRef.current) : null);

    const warn = (kind: Warning) => {
      const room = roomRef.current;
      const agent = agentRef.current;
      setFaceNote(kind);
      if (!room || !agent) return;
      void room.localParticipant
        .performRpc({ destinationIdentity: agent.identity, method: RPC_WARN, payload: kind })
        .catch(() => undefined);
    };

    /** The problem is present now: warn when it has lasted its threshold since it began, or
     *  since the last warning finished playing (D79: every time, no limit). */
    const ongoing = (kind: Warning, now: number) => {
      const start = (since[kind] ??= now);
      const last = warnedAt[kind];
      const from = last !== undefined && last >= start ? last + WARNING_PLAYS_MS : start;
      if (now - from >= THRESHOLD_MS[kind]) {
        warnedAt[kind] = now;
        warnings[kind] = (warnings[kind] ?? 0) + 1;
        warn(kind);
      }
    };

    /** The problem has stopped: write the note if it lasted long enough to be warned about. */
    const over = (kind: Warning, now: number, extra: Record<string, string | number> = {}) => {
      const start = since[kind];
      if (start === undefined) return;
      const count = warnings[kind] ?? 0;
      if (count > 0) {
        note({ type: kind, clock_ms: at(start), payload: { duration_ms: now - start, warned: count, ...extra } });
        setFaceNote((current) => (current === kind ? null : current));
      }
      delete since[kind];
      delete warnedAt[kind];
      delete warnings[kind];
    };

    const tick = () => {
      if (stopped || !tracker) return;
      let s: Sample | null = null;
      try {
        s = tracker.sample(video);
      } catch {
        s = null;
      }
      const now = Date.now();
      // Warnings wait while a blocking screen is up (the interview is paused then).
      const paused = started.current.size > 0;
      if (s && !paused) {
        // No face.
        if (s.faces === 0) ongoing("face_missing", now);
        else over("face_missing", now);

        // More than one face.
        if (s.faces > 1) {
          manyMax = Math.max(manyMax, s.faces);
          ongoing("multiple_faces", now);
        } else {
          over("multiple_faces", now, { faces: manyMax });
          manyMax = 0;
        }

        // Looking away, only on the candidate's turn.
        const where = baseline && s.faces === 1 && turnRef.current ? lookingAway(s, baseline) : null;
        if (where) {
          if (since.looking_away === undefined) awayWhere = where;
          ongoing("looking_away", now);
        } else {
          over("looking_away", now, { direction: awayWhere });
        }

        // Another voice: speech on the mic while the candidate's lips stay closed (or no face),
        // on their turn, and not just after the AI spoke (its voice can leak into the mic).
        if (agentRef.current?.isSpeaking) lastAgentVoice = now;
        const mic = voice.attach(roomRef.current);
        if (mic) lastVoice = now;
        const lipsShut = s.faces === 0 || s.mouthOpen < LIPS_CLOSED;
        const voiceNow = now - lastVoice < VOICE_GAP_MS;
        if (turnRef.current && now - lastAgentVoice > AGENT_ECHO_MS && voiceNow && lipsShut) {
          ongoing("other_voice", now);
        } else {
          over("other_voice", now);
        }

        // Reading, only while the candidate is speaking (a note, no spoken warning).
        if (baseline && s.faces === 1 && turnRef.current && (roomRef.current?.localParticipant.isSpeaking ?? false)) {
          const returns = reading.add(now, s.gazeX);
          if (returns >= READING_RETURNS && now - lastReading > READING_COOLDOWN_MS) {
            lastReading = now;
            note({ type: "possible_reading", clock_ms: at(now - 12_000), payload: { duration_ms: 12_000, line_returns: returns } });
            reading.reset();
          }
        }
      }
      timer = window.setTimeout(tick, SAMPLE_MS);
    };

    void AttentionTracker.create().then((t) => {
      if (stopped) {
        t?.close();
        return;
      }
      tracker = t;
      setAttention(t ? "on" : "off");
      if (t) tick();
    });
    return () => {
      stopped = true;
      window.clearTimeout(timer);
      tracker?.close();
      voice.close();
      video.srcObject = null;
    };
  }, [camera, ended, note, roomRef, agentRef]);

  // At the end: close any open notes and leave full screen.
  useEffect(() => {
    if (!ended) return;
    for (const v of Array.from(started.current.keys())) finish(v);
    if (document.fullscreenElement) void document.exitFullscreen().catch(() => undefined);
    // Give the recorders a moment to hand over their last chunk, then release camera and screen.
    const timer = window.setTimeout(stopAll, 4000);
    return () => window.clearTimeout(timer);
  }, [ended, finish]);

  async function fix(v: Violation) {
    setFixError(null);
    try {
      if (v === "fullscreen") await document.documentElement.requestFullscreen();
      if (v === "screen") {
        const stream = await openScreen();
        setScreen(stream);
        finish("screen");
      }
      if (v === "camera") {
        const stream = await openCamera();
        setCamera(stream);
        finish("camera");
      }
      if (v === "tab") window.focus();
    } catch (e) {
      setFixError(
        e instanceof ScreenChoiceError
          ? "Please choose \u201cEntire screen\u201d, not a window or a tab."
          : "That didn't work. Allow it in your browser, then try again.",
      );
    }
  }

  const order: Violation[] = ["screen", "camera", "fullscreen", "tab"];
  const blocking = ended ? [] : order.filter((v) => violations.has(v));

  return (
    <>
      <div className="flex flex-wrap items-center gap-3">
        <video
          ref={selfView}
          autoPlay
          muted
          playsInline
          aria-label="Your camera"
          className="h-24 w-40 rounded-xl border border-border bg-muted object-cover [transform:scaleX(-1)]"
        />
        <div className="flex flex-wrap gap-1.5">
          <Badge variant={live(camera) ? "outline" : "warning"} className="gap-1">
            <Camera className="size-3.5" /> Camera
          </Badge>
          <Badge variant={live(screen) ? "outline" : "warning"} className="gap-1">
            <ScreenShare className="size-3.5" /> Screen shared
          </Badge>
          <Badge variant={violations.has("fullscreen") ? "warning" : "outline"} className="gap-1">
            <Maximize className="size-3.5" /> Full screen
          </Badge>
          <Badge variant="outline" className="gap-1" title="Notes for a person to check. They never change your score.">
            <Eye className="size-3.5" /> {attention === "on" ? "Attention check on" : attention === "off" ? "Attention check unavailable" : "Starting attention check…"}
          </Badge>
        </div>
      </div>
      {faceNote && !ended && (
        <p role="alert" className="rounded-lg bg-warning/10 px-3 py-2 text-sm text-warning">
          {BANNER[faceNote]}
        </p>
      )}

      {blocking.length > 0 && (
        <div role="alertdialog" aria-modal className="fixed inset-0 z-50 grid place-items-center bg-background/95 p-6 backdrop-blur">
          <div className={cn("flex max-w-md flex-col items-center gap-4 text-center")}>
            <MonitorUp className="size-10 text-warning" />
            <h2 className="text-heading">{MESSAGE[blocking[0]].title}</h2>
            <p className="text-muted-foreground">
              {MESSAGE[blocking[0]].body} The interviewer has paused and will carry on when you&apos;re back. This is noted
              for the person reviewing your interview.
            </p>
            <div className="flex flex-wrap justify-center gap-2">
              {blocking.map((v) => (
                <Button key={v} onClick={() => void fix(v)}>
                  {v === "screen" ? "Share entire screen" : v === "camera" ? "Turn on camera" : v === "fullscreen" ? "Return to full screen" : "Back to the interview"}
                </Button>
              ))}
            </div>
            {fixError && <p className="text-sm text-destructive">{fixError}</p>}
          </div>
        </div>
      )}
    </>
  );
}
