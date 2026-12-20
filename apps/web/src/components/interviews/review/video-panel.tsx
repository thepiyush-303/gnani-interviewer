"use client";

import { Camera, MonitorUp, Video } from "lucide-react";
import { useCallback, useEffect, useImperativeHandle, useRef, useState, type Ref } from "react";

import type { SessionDetail } from "@interviewer/ts-client";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { errorMessage } from "@/lib/client";
import { formatClock } from "@/lib/labels";

type Take = SessionDetail["media"][number];
export type VideoHandle = { seek: (ms: number) => void };

/** The take of each kind with the most video: a reload mid-interview starts a new, shorter one. */
function mainTakes(media: Take[]): Take[] {
  const best = new Map<string, Take>();
  for (const t of media) {
    const prev = best.get(t.kind);
    if (!prev || t.chunks > prev.chunks) best.set(t.kind, t);
  }
  return ["camera", "screen"].flatMap((k) => (best.has(k) ? [best.get(k)!] : []));
}

/**
 * Camera and screen recordings (decisions.md D74), side by side. When the audio plays, the
 * videos follow it; without the audio they play on their own. Loading is a click, and logged.
 */
export function VideoPanel({
  detail,
  audio,
  nowMs,
  onReady,
  ref,
}: {
  detail: SessionDetail;
  audio: React.RefObject<HTMLAudioElement | null>;
  nowMs: number | null;
  onReady: () => void;
  ref: Ref<VideoHandle>;
}) {
  const takes = mainTakes(detail.media);
  const [urls, setUrls] = useState<Record<string, string> | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const els = useRef<Record<string, HTMLVideoElement | null>>({});

  useEffect(() => () => void (urls && Object.values(urls).forEach((u) => URL.revokeObjectURL(u))), [urls]);

  async function load() {
    setLoading(true);
    setError(null);
    try {
      const out: Record<string, string> = {};
      for (const t of takes) {
        const res = await fetch(`/api/v1/interviews/${detail.interview_id}/sessions/${detail.id}/media/${t.kind}/${t.take}`, {
          cache: "no-store",
        });
        if (!res.ok) throw new Error(`Couldn't load the ${t.kind} video (${res.status}).`);
        out[t.kind] = URL.createObjectURL(await res.blob());
      }
      setUrls(out);
      onReady();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setLoading(false);
    }
  }

  const place = useCallback(
    (ms: number, play: boolean | null) => {
      for (const t of takes) {
        const el = els.current[t.kind];
        if (!el) continue;
        const at = Math.max(0, (ms - t.take) / 1000);
        if (Math.abs(el.currentTime - at) > 0.4) el.currentTime = at;
        if (play === true && el.paused) void el.play().catch(() => undefined);
        if (play === false && !el.paused) el.pause();
      }
    },
    [takes],
  );

  useImperativeHandle(ref, () => ({ seek: (ms: number) => place(ms, true) }), [place]);

  // Follow the audio while it plays.
  useEffect(() => {
    const a = audio.current;
    if (!urls || nowMs === null || !a) return;
    place(nowMs, !a.paused);
  }, [nowMs, urls, audio, place]);

  if (takes.length === 0) return null;
  const total = Math.max(...takes.map((t) => t.chunks)) * 5000;

  return (
    <Card>
      <CardHeader>
        <CardTitle>Camera and screen</CardTitle>
        <CardDescription>Recorded by the candidate&apos;s browser. Clicking a line, a quote or a flag jumps here too.</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {urls ? (
          <div className="grid gap-3 md:grid-cols-2">
            {takes.map((t) => (
              <figure key={t.kind} className="flex flex-col gap-1">
                <video
                  ref={(el) => {
                    els.current[t.kind] = el;
                  }}
                  src={urls[t.kind]}
                  muted
                  playsInline
                  controls={!audio.current}
                  className="aspect-video w-full rounded-xl border border-border bg-black object-contain"
                />
                <figcaption className="flex items-center gap-1.5 text-xs text-muted-foreground">
                  {t.kind === "camera" ? <Camera className="size-3.5" /> : <MonitorUp className="size-3.5" />}
                  {t.kind === "camera" ? "Camera" : "Entire screen"} · starts at {formatClock(t.take)}
                </figcaption>
              </figure>
            ))}
          </div>
        ) : (
          <div className="flex flex-wrap items-center gap-3">
            <Button variant="outline" onClick={() => void load()} disabled={loading}>
              <Video />
              {loading ? "Loading…" : "Load camera and screen"}
            </Button>
            <span className="text-sm text-muted-foreground">about {formatClock(total)} · opening it is logged</span>
          </div>
        )}
        {error && <p className="text-sm text-destructive">{error}</p>}
      </CardContent>
    </Card>
  );
}
