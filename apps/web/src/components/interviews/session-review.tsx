"use client";

import { ChevronRight, Lock, Play } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { SessionDetail, SessionHealth, TranscriptLine } from "@interviewer/ts-client";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { LinkButton } from "@/components/ui/link-button";
import { ApiError, api, call, errorMessage } from "@/lib/client";
import { END_REASON_LABEL, SESSION_STATUS_LABEL, formatClock, formatDate } from "@/lib/labels";
import { cn } from "@/lib/utils";

import { VideoPanel, type VideoHandle } from "./review/video-panel";

const STATUS_VARIANT: Record<SessionDetail["status"], "success" | "warning" | "outline" | "secondary"> = {
  created: "outline",
  live: "secondary",
  completed: "success",
  ended_by_candidate: "secondary",
  interrupted: "warning",
  failed: "warning",
};

const PROBLEM_LABEL: Record<string, string> = {
  speech_error: "Speech service errors",
  recording_error: "Part of the recording may be missing",
};

/**
 * One interview attempt: the recording, a transcript you can click to jump to, the facts,
 * and a folded "Interview health" panel (decisions.md Q20, D56–D57).
 */
export function SessionReview() {
  const { id, sessionId } = useParams<{ id: string; sessionId: string }>();
  const [detail, setDetail] = useState<SessionDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    call(
      api.GET("/v1/interviews/{interview_id}/sessions/{session_id}", {
        params: { path: { interview_id: id, session_id: sessionId } },
      }),
    ).then(setDetail, (e) => setError(errorMessage(e)));
  }, [id, sessionId]);

  if (error) return <p className="text-destructive">{error}</p>;
  // While another attempt loads, the previous one isn't shown.
  if (!detail || detail.id !== sessionId) return <p className="text-muted-foreground">Loading interview…</p>;
  return <Review key={detail.id} detail={detail} />;
}

function Review({ detail }: { detail: SessionDetail }) {
  const audio = useRef<HTMLAudioElement>(null);
  const [now, setNow] = useState<number | null>(null);
  const [audioReady, setAudioReady] = useState(false);
  const [videoReady, setVideoReady] = useState(false);
  const videos = useRef<VideoHandle | null>(null);
  const base = `/app/interviews/${detail.interview_id}`;

  // The audio leads when it's loaded, and the videos follow it; otherwise the videos jump.
  const seek = useCallback((ms: number) => {
    const el = audio.current;
    if (el) {
      el.currentTime = ms / 1000;
      void el.play();
      return;
    }
    videos.current?.seek(ms);
  }, []);

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-start gap-3">
        <div className="flex flex-col gap-1">
          <span className="text-micro uppercase tracking-wider text-muted-foreground">{detail.interview_title}</span>
          <h1 className="text-title">{detail.candidate_name || "Candidate"}</h1>
        </div>
        <LinkButton href={`${base}?tab=candidates`} variant="outline" size="sm" className="ml-auto">
          Back to candidates
        </LinkButton>
      </div>

      {detail.attempts.length > 1 && <Attempts detail={detail} base={base} />}

      <Facts detail={detail} />

      {detail.can_view_content ? (
        <>
          <Recording
            detail={detail}
            audio={audio}
            onReady={() => setAudioReady(true)}
            onTime={(ms) => setNow(ms)}
          />
          <VideoPanel ref={videos} detail={detail} audio={audio} nowMs={now} onReady={() => setVideoReady(true)} />
          <Transcript detail={detail} now={now} canSeek={audioReady || videoReady} onSeek={seek} />
          <IntegrityNotes health={detail.health} />
        </>
      ) : (
        <p className="flex items-center gap-2 rounded-lg bg-muted px-4 py-3 text-sm text-muted-foreground">
          <Lock className="size-4 shrink-0" />
          Recordings and transcripts are open to Admins, Recruiters and Hiring Managers. You can see the facts of
          this interview.
        </p>
      )}

      <Health health={detail.health} />
    </div>
  );
}

function Attempts({ detail, base }: { detail: SessionDetail; base: string }) {
  return (
    <nav aria-label="Attempts" className="flex flex-wrap items-center gap-2 text-sm">
      <span className="text-muted-foreground">Attempts:</span>
      {detail.attempts.map((a) =>
        a.id === detail.id ? (
          <Badge key={a.id} variant="default" aria-current="page">
            {a.attempt_no} · {SESSION_STATUS_LABEL[a.status]}
          </Badge>
        ) : (
          <Badge key={a.id} variant="outline" render={<Link href={`${base}/sessions/${a.id}`} />}>
            {a.attempt_no} · {SESSION_STATUS_LABEL[a.status]}
          </Badge>
        ),
      )}
    </nav>
  );
}

function Facts({ detail }: { detail: SessionDetail }) {
  const reason = detail.end_reason ? (END_REASON_LABEL[detail.end_reason] ?? detail.end_reason) : null;
  const facts: [string, string][] = [
    ["Date", formatDate(detail.live_at ?? detail.created_at)],
    [
      "Time used",
      detail.clock_ms != null ? `${formatClock(detail.clock_ms)} of ${detail.planned_min} min` : `${detail.planned_min} min planned`,
    ],
    ["Questions asked", `${detail.questions_asked} of ${detail.questions_total}`],
    ["Repeats asked for", String(detail.repeats)],
  ];
  return (
    <Card>
      <CardContent className="flex flex-col gap-4">
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant={STATUS_VARIANT[detail.status]}>{SESSION_STATUS_LABEL[detail.status]}</Badge>
          {reason && <span className="text-sm text-muted-foreground">{reason}</span>}
          {detail.attempt_no > 1 && <span className="text-sm text-muted-foreground">· attempt {detail.attempt_no}</span>}
        </div>
        <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {facts.map(([label, value]) => (
            <div key={label} className="flex flex-col gap-0.5">
              <dt className="text-xs text-muted-foreground">{label}</dt>
              <dd className="font-medium tabular-nums">{value}</dd>
            </div>
          ))}
        </dl>
      </CardContent>
    </Card>
  );
}

type AudioState = { kind: "idle" } | { kind: "loading" } | { kind: "ready"; url: string; failed: number } | { kind: "error"; message: string };

function Recording({
  detail,
  audio,
  onReady,
  onTime,
}: {
  detail: SessionDetail;
  audio: React.RefObject<HTMLAudioElement | null>;
  onReady: () => void;
  onTime: (ms: number) => void;
}) {
  const rec = detail.recording;
  const [state, setState] = useState<AudioState>({ kind: "idle" });

  // Free the downloaded audio when leaving the page.
  useEffect(() => () => void (state.kind === "ready" && URL.revokeObjectURL(state.url)), [state]);

  // Loading is a deliberate click: every playback is written to the audit log (D56).
  async function load() {
    setState({ kind: "loading" });
    try {
      const response = await fetch(`/api/v1/interviews/${detail.interview_id}/sessions/${detail.id}/recording`, {
        cache: "no-store",
      });
      if (!response.ok) {
        const body = (await response.json().catch(() => null)) as { detail?: { message?: string } } | null;
        throw new ApiError(response.status, "error", body?.detail?.message ?? `Couldn't load the recording (${response.status}).`);
      }
      const url = URL.createObjectURL(await response.blob());
      // Piece numbers that failed their integrity check, e.g. "3,5" (they play as silence).
      const failed = response.headers.get("x-recording-failed-pieces")?.split(",").filter(Boolean).length ?? 0;
      setState({ kind: "ready", url, failed });
      onReady();
    } catch (e) {
      setState({ kind: "error", message: errorMessage(e) });
    }
  }

  let body: React.ReactNode;
  if (rec.deleted_at) {
    body = <p className="text-sm text-muted-foreground">Deleted on {formatDate(rec.deleted_at)}, as the company&apos;s retention period requires.</p>;
  } else if (!rec.recorded) {
    body = <p className="text-sm text-muted-foreground">Not recorded: the candidate didn&apos;t agree to recording.</p>;
  } else if (rec.pieces === 0) {
    body = <p className="text-sm text-muted-foreground">Recording was on, but no audio arrived.</p>;
  } else if (state.kind === "ready") {
    body = (
      <>
        {/* The transcript below is the text version of this audio. */}
        <audio
          ref={audio}
          src={state.url}
          controls
          autoPlay
          className="w-full"
          onTimeUpdate={(e) => onTime(e.currentTarget.currentTime * 1000)}
        />
        {state.failed > 0 && (
          <p className="text-xs text-warning">{state.failed} part(s) failed their integrity check and play as silence.</p>
        )}
      </>
    );
  } else {
    body = (
      <div className="flex flex-wrap items-center gap-3">
        <Button onClick={() => void load()} disabled={state.kind === "loading"}>
          <Play />
          {state.kind === "loading" ? "Loading…" : "Play recording"}
        </Button>
        <span className="text-sm text-muted-foreground">
          {formatClock(rec.duration_ms)} · {(rec.size_bytes / 1_000_000).toFixed(1)} MB · playing it is logged
        </span>
        {state.kind === "error" && <p className="w-full text-sm text-destructive">{state.message}</p>}
      </div>
    );
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Recording</CardTitle>
        {rec.pieces > 0 && <CardDescription>Left channel: candidate. Right channel: AI interviewer.</CardDescription>}
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {body}
        {rec.missing_pieces.length > 0 && !rec.deleted_at && (
          <p className="text-xs text-muted-foreground">
            {rec.missing_pieces.length} gap(s) of up to 30 s where audio didn&apos;t arrive; they play as silence.
          </p>
        )}
      </CardContent>
    </Card>
  );
}

function speakerLabel(line: TranscriptLine): string {
  return line.speaker === "agent" ? "AI interviewer" : "Candidate";
}

function Transcript({
  detail,
  now,
  canSeek,
  onSeek,
}: {
  detail: SessionDetail;
  now: number | null;
  canSeek: boolean;
  onSeek: (ms: number) => void;
}) {
  const lines = detail.transcript;
  // The line being heard: the last one that started at or before the playback time.
  const current = useMemo(() => {
    if (now == null || !lines) return -1;
    let found = -1;
    lines.forEach((l, i) => {
      if (l.started_ms != null && l.started_ms <= now) found = i;
    });
    return found;
  }, [lines, now]);

  return (
    <Card>
      <CardHeader>
        <CardTitle>Transcript</CardTitle>
        {lines && lines.length > 0 && (
          <CardDescription>
            {detail.recording.pieces > 0
              ? `${canSeek ? "Click a time to hear that moment." : "Play the recording to jump to any line."} Speech-to-text can mishear words, so check what matters against the recording.`
              : "Speech-to-text can mishear words."}
          </CardDescription>
        )}
      </CardHeader>
      <CardContent>
        {detail.transcript_deleted_at ? (
          <p className="text-sm text-muted-foreground">
            Deleted on {formatDate(detail.transcript_deleted_at)}, as the company&apos;s retention period requires.
          </p>
        ) : !lines || lines.length === 0 ? (
          <p className="text-sm text-muted-foreground">Nothing was said in this attempt.</p>
        ) : (
          <ol className="flex flex-col gap-1">
            {lines.map((line, i) => (
              <li
                key={line.seq}
                aria-current={i === current ? "true" : undefined}
                className={cn(
                  "grid grid-cols-[4.5rem_1fr] gap-3 rounded-lg px-3 py-2 transition-colors",
                  i === current && "bg-muted",
                )}
              >
                <div className="pt-0.5">
                  {line.started_ms != null &&
                    (canSeek ? (
                      <button
                        type="button"
                        onClick={() => onSeek(line.started_ms ?? 0)}
                        className="font-mono text-xs text-signal tabular-nums hover:underline"
                        aria-label={`Play from ${formatClock(line.started_ms)}`}
                      >
                        {formatClock(line.started_ms)}
                      </button>
                    ) : (
                      <span className="font-mono text-xs text-muted-foreground tabular-nums">{formatClock(line.started_ms)}</span>
                    ))}
                </div>
                <div className="flex flex-col gap-0.5">
                  <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                    <span className={cn("font-medium", line.speaker === "candidate" && "text-foreground")}>
                      {speakerLabel(line)}
                    </span>
                    {line.question_no != null && <Badge variant="outline">Q{line.question_no}</Badge>}
                    {line.kind === "repeat" && <span>repeated</span>}
                    {line.kind === "request" && <span>asked the interviewer</span>}
                    {line.kind === "prompt" && <span>prompt</span>}
                    {line.kind === "probe" && <span>follow-up</span>}
                    {line.interrupted && <span>interrupted</span>}
                  </div>
                  <p className={cn("text-sm", line.speaker === "agent" && "text-muted-foreground")}>{line.text}</p>
                </div>
              </li>
            ))}
          </ol>
        )}
      </CardContent>
    </Card>
  );
}

/**
 * Moments the candidate asked the interviewer to break its rules (Phase 5a, D69). The interviewer
 * gave a neutral reply and carried on; this is a note for a person to read, not a score.
 */
function IntegrityNotes({ health }: { health: SessionHealth }) {
  const flags = health.events.filter((e) => e.type === "integrity_flag");
  if (flags.length === 0) return null;
  return (
    <div className="flex flex-col gap-1 rounded-xl border border-warning/40 px-4 py-3 text-sm">
      <p className="font-medium">
        {flags.length} integrity note{flags.length > 1 ? "s" : ""}
      </p>
      <p className="text-muted-foreground">
        The candidate asked the interviewer for answers, a score or its instructions. It declined and went on.
        Read the transcript around {flags.length > 1 ? "these moments" : "this moment"} before drawing any
        conclusion.
      </p>
      <p className="font-mono text-xs text-muted-foreground">
        {flags.map((e) => (e.clock_ms != null ? formatClock(e.clock_ms) : "–")).join(", ")}
      </p>
    </div>
  );
}

function ms(value: number | null | undefined): string {
  return value == null ? "–" : `${(value / 1000).toFixed(2)} s`;
}

/** How the conversation flowed (Phase 4): counted from the worker's events. */
const FLOW: { label: string; types: string[] }[] = [
  { label: "Candidate talked over the AI", types: ["interrupted"] },
  { label: "AI spoke too soon (cut-ins)", types: ["cut_in"] },
  { label: "Listening sounds ignored", types: ["backchannel"] },
  { label: "Silence prompts", types: ["silence_prompt"] },
  { label: "Asked for a moment", types: ["hold_started"] },
  { label: "Follow-ups asked", types: ["probe_asked"] },
  { label: "Questions skipped for time", types: ["question_skipped"] },
];

function Health({ health }: { health: SessionHealth }) {
  const speech = health.speech as { mode?: string; stt_model?: string; tts_model?: string; voice?: string };
  const latency = health.latency;
  const count = (types: string[]) => health.events.filter((e) => types.includes(e.type)).length;
  return (
    <details className="group rounded-3xl border border-border bg-card px-6 py-4">
      <summary className="flex cursor-pointer list-none items-center gap-2 font-medium">
        <ChevronRight className="size-4 transition-transform group-open:rotate-90" />
        Interview health
        {health.problems.length > 0 && (
          <Badge variant="warning" className="ml-2">
            {health.problems.length} problem{health.problems.length > 1 ? "s" : ""}
          </Badge>
        )}
      </summary>
      <div className="mt-4 flex flex-col gap-4 text-sm">
        <p className="text-muted-foreground">How the technology behaved. This is not about the candidate.</p>
        {health.problems.length > 0 && (
          <ul className="list-disc pl-5 text-warning">
            {health.problems.map((p) => (
              <li key={p}>{PROBLEM_LABEL[p] ?? p}</li>
            ))}
          </ul>
        )}
        <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <Fact label="Speech">
            {speech.mode === "fake" ? "Test mode (stand-in voice)" : [speech.stt_model, speech.tts_model].filter(Boolean).join(" + ") || "–"}
          </Fact>
          <Fact label="Reply delay (typical)">{ms(latency?.voice_to_voice_p50_ms)}</Fact>
          <Fact label="Reply delay (slowest 5%)">{ms(latency?.voice_to_voice_p95_ms)}</Fact>
          <Fact label="Turns">{String(latency?.turns ?? health.turns.length)}</Fact>
        </dl>
        <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
          {FLOW.map((f) => (
            <Fact key={f.label} label={f.label}>
              {String(count(f.types))}
            </Fact>
          ))}
        </dl>
        {health.events.length > 0 && (
          <div className="flex flex-col gap-1">
            <p className="text-xs text-muted-foreground">Events</p>
            <ol className="flex flex-col gap-0.5 font-mono text-xs">
              {health.events.map((e, i) => (
                <li key={i} className="flex gap-3">
                  <span className="w-14 text-muted-foreground tabular-nums">{e.clock_ms != null ? formatClock(e.clock_ms) : ""}</span>
                  <span>{e.type}</span>
                </li>
              ))}
            </ol>
          </div>
        )}
      </div>
    </details>
  );
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="font-medium tabular-nums">{children}</dd>
    </div>
  );
}
