/**
 * Small SVG diagram primitives for the /architecture page. Hand-placed coordinates (no
 * layout engine, no dependencies), coloured with the theme's tokens so both themes work.
 */

type Pt = readonly [number, number];

export type Tone = "browser" | "service" | "data" | "outside";

const TONE: Record<Tone, string> = {
  browser: "fill-chart-1/10 stroke-chart-1/70",
  service: "fill-chart-2/10 stroke-chart-2/70",
  data: "fill-chart-3/10 stroke-chart-3/70",
  outside: "fill-chart-4/10 stroke-chart-4/70",
};

export const TONE_LABEL: Record<Tone, string> = {
  browser: "Browser",
  service: "Our services",
  data: "Data",
  outside: "Outside service",
};

export type DiagramNode = {
  x: number;
  y: number;
  w: number;
  h: number;
  title: string;
  sub?: string;
  tone: Tone;
};

export type DiagramEdge = {
  points: Pt[];
  label?: string;
  labelAt?: Pt;
  labelAnchor?: "start" | "middle" | "end";
  dashed?: boolean;
  /** Arrowheads at both ends. */
  both?: boolean;
};

export type DiagramFrame = { x: number; y: number; w: number; h: number; label: string };

function Markers({ id }: { id: string }) {
  return (
    <defs>
      <marker
        id={`${id}-arrow`}
        viewBox="0 0 10 10"
        refX="9"
        refY="5"
        markerWidth="7"
        markerHeight="7"
        orient="auto-start-reverse"
      >
        <path d="M0,0 L10,5 L0,10 z" className="fill-muted-foreground" />
      </marker>
    </defs>
  );
}

function Label({ at, text, anchor = "middle" }: { at: Pt; text: string; anchor?: "start" | "middle" | "end" }) {
  return (
    <text
      x={at[0]}
      y={at[1]}
      textAnchor={anchor}
      dominantBaseline="middle"
      className="fill-muted-foreground stroke-card text-[11px]"
      strokeWidth={4}
      style={{ paintOrder: "stroke" }}
    >
      {text}
    </text>
  );
}

function Box({ node }: { node: DiagramNode }) {
  const cx = node.x + node.w / 2;
  const cy = node.y + node.h / 2;
  return (
    <g>
      <rect x={node.x} y={node.y} width={node.w} height={node.h} rx={12} className={TONE[node.tone]} strokeWidth={1.25} />
      <text
        x={cx}
        y={node.sub ? cy - 8 : cy}
        textAnchor="middle"
        dominantBaseline="middle"
        className="fill-foreground text-[13.5px] font-semibold"
      >
        {node.title}
      </text>
      {node.sub && (
        <text x={cx} y={cy + 11} textAnchor="middle" dominantBaseline="middle" className="fill-muted-foreground text-[11px]">
          {node.sub}
        </text>
      )}
    </g>
  );
}

export function BoxDiagram({
  id,
  title,
  width,
  height,
  nodes,
  edges,
  frames = [],
  legend = false,
}: {
  id: string;
  title: string;
  width: number;
  height: number;
  nodes: DiagramNode[];
  edges: DiagramEdge[];
  frames?: DiagramFrame[];
  legend?: boolean;
}) {
  const tones = [...new Set(nodes.map((n) => n.tone))];
  const total = legend ? height + 36 : height;
  return (
    <div className="overflow-x-auto">
      <svg viewBox={`0 0 ${width} ${total}`} role="img" aria-label={title} className="h-auto w-full min-w-[720px]">
        <Markers id={id} />
        {frames.map((f) => (
          <g key={f.label}>
            <rect
              x={f.x}
              y={f.y}
              width={f.w}
              height={f.h}
              rx={16}
              className="fill-none stroke-border"
              strokeWidth={1.5}
              strokeDasharray="6 5"
            />
            <text x={f.x + 14} y={f.y + 16} className="fill-faint text-[11px] font-medium tracking-wide uppercase">
              {f.label}
            </text>
          </g>
        ))}
        {edges.map((e, i) => (
          <polyline
            key={i}
            points={e.points.map((p) => p.join(",")).join(" ")}
            className="fill-none stroke-muted-foreground/70"
            strokeWidth={1.4}
            strokeDasharray={e.dashed ? "5 4" : undefined}
            markerEnd={`url(#${id}-arrow)`}
            markerStart={e.both ? `url(#${id}-arrow)` : undefined}
          />
        ))}
        {nodes.map((n) => (
          <Box key={n.title} node={n} />
        ))}
        {edges.map((e, i) =>
          e.label && e.labelAt ? <Label key={i} at={e.labelAt} text={e.label} anchor={e.labelAnchor} /> : null,
        )}
        {legend && (
          <g transform={`translate(20 ${height + 12})`}>
            {tones.map((t, i) => (
              <g key={t} transform={`translate(${i * 150} 0)`}>
                <rect width={14} height={14} rx={4} className={TONE[t]} strokeWidth={1.25} />
                <text x={22} y={7} dominantBaseline="middle" className="fill-muted-foreground text-[12px]">
                  {TONE_LABEL[t]}
                </text>
              </g>
            ))}
          </g>
        )}
      </svg>
    </div>
  );
}

export type SeqMessage = { from: number; to: number; label: string; reply?: boolean };
export type SeqItem = SeqMessage | { loop: string; items: SeqMessage[] };

const ROW = 34;

export function SequenceDiagram({
  id,
  title,
  actors,
  items,
  width = 1040,
}: {
  id: string;
  title: string;
  actors: { name: string; tone: Tone }[];
  items: SeqItem[];
  width?: number;
}) {
  const pad = 20;
  const col = (width - pad * 2) / actors.length;
  const xs = actors.map((_, i) => pad + col * i + col / 2);
  const boxW = Math.min(col - 16, 150);

  // Lay out rows: each message takes one row; a loop adds a header and a footer.
  type Placed = { msg: SeqMessage; y: number; n: number };
  const placed: Placed[] = [];
  const loops: { label: string; y0: number; y1: number }[] = [];
  let y = 92;
  let n = 1;
  for (const item of items) {
    if ("loop" in item) {
      const y0 = y - 14;
      y += 18;
      for (const msg of item.items) {
        placed.push({ msg, y, n: n++ });
        y += ROW;
      }
      loops.push({ label: item.loop, y0, y1: y - 12 });
      y += 14;
    } else {
      placed.push({ msg: item, y, n: n++ });
      y += ROW;
    }
  }
  const height = y + 4;

  return (
    <div className="overflow-x-auto">
      <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label={title} className="h-auto w-full min-w-[760px]">
        <Markers id={id} />
        {xs.map((x, i) => (
          <line key={i} x1={x} x2={x} y1={56} y2={height - 4} className="stroke-border" strokeWidth={1.5} strokeDasharray="4 4" />
        ))}
        {loops.map((l) => (
          <g key={l.label}>
            <rect
              x={pad + 4}
              y={l.y0}
              width={width - pad * 2 - 8}
              height={l.y1 - l.y0}
              rx={10}
              className="fill-chart-2/5 stroke-chart-2/40"
              strokeWidth={1.25}
            />
            <text x={pad + 16} y={l.y0 + 14} className="fill-ai text-[11px] font-semibold uppercase tracking-wide">
              loop · {l.label}
            </text>
          </g>
        ))}
        {actors.map((a, i) => (
          <g key={a.name}>
            <rect x={xs[i] - boxW / 2} y={10} width={boxW} height={44} rx={10} className={TONE[a.tone]} strokeWidth={1.25} />
            <text x={xs[i]} y={32} textAnchor="middle" dominantBaseline="middle" className="fill-foreground text-[12.5px] font-semibold">
              {a.name}
            </text>
          </g>
        ))}
        {placed.map(({ msg, y: my, n: num }) => {
          const x1 = xs[msg.from];
          const x2 = xs[msg.to];
          const text = `${num}. ${msg.label}`;
          if (msg.from === msg.to) {
            return (
              <g key={num}>
                <polyline
                  points={`${x1},${my - 6} ${x1 + 26},${my - 6} ${x1 + 26},${my + 8} ${x1 + 4},${my + 8}`}
                  className="fill-none stroke-muted-foreground/70"
                  strokeWidth={1.4}
                  markerEnd={`url(#${id}-arrow)`}
                />
                <Label at={[x1 + 34, my + 1]} text={text} anchor="start" />
              </g>
            );
          }
          const dir = x2 > x1 ? 1 : -1;
          return (
            <g key={num}>
              <line
                x1={x1}
                x2={x2 - dir * 2}
                y1={my}
                y2={my}
                className="stroke-muted-foreground/70"
                strokeWidth={1.4}
                strokeDasharray={msg.reply ? "5 4" : undefined}
                markerEnd={`url(#${id}-arrow)`}
              />
              <Label at={[(x1 + x2) / 2, my - 10]} text={text} />
            </g>
          );
        })}
      </svg>
    </div>
  );
}
