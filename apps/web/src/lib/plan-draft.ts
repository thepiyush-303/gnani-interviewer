/**
 * Helpers for the interview-plan draft the editor works on.
 *
 * The draft is stored as-is (decisions.md Q15, D10), so while someone is editing it
 * is often not a valid plan yet. The API's checker reports what is wrong; these
 * helpers only keep the editor's own changes tidy (ids, signal ids, provenance).
 */
import type {
  AiOrigin,
  Competency,
  InterviewSettings,
  Issue,
  LibraryCompetency,
  LibraryQuestion,
  LibraryScreening,
  LevelBand,
  PlanRole,
  Question,
  ScreeningQuestion,
} from "@interviewer/ts-client";

export type Draft = {
  schema_version?: number;
  role: Partial<PlanRole>;
  competencies: Competency[];
  questions: Question[];
  resume_slots?: unknown[];
  screening: ScreeningQuestion[];
  settings: InterviewSettings;
  [key: string]: unknown;
};

/** Fill in missing sections so the editor can rely on them being arrays and objects. */
export function asDraft(raw: Record<string, unknown>): Draft {
  const draft = { ...raw } as Draft;
  draft.role = (raw.role as Partial<PlanRole> | undefined) ?? {};
  draft.competencies = Array.isArray(raw.competencies) ? (raw.competencies as Competency[]) : [];
  draft.questions = Array.isArray(raw.questions) ? (raw.questions as Question[]) : [];
  draft.screening = Array.isArray(raw.screening) ? (raw.screening as ScreeningQuestion[]) : [];
  draft.settings = (raw.settings as InterviewSettings | undefined) ?? {
    max_probes: 2,
    warmup: true,
    practice_question: true,
    candidate_qa: true,
    proctoring: true,
  };
  return draft;
}

/** Issues at exactly this path, or below it when `nested` is set. */
export function issuesAt(issues: Issue[], path: string, nested = false): Issue[] {
  return issues.filter(
    (i) =>
      i.path === path ||
      (nested && (i.path.startsWith(`${path}.`) || i.path.startsWith(`${path}[`))),
  );
}

/** A lower-case snake_case id that isn't taken yet (the plan's id format). */
export function uniqueId(base: string, taken: Iterable<string>): string {
  const used = new Set(taken);
  let stem = base
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .slice(0, 50);
  if (!/^[a-z]/.test(stem)) stem = `x_${stem}`;
  if (stem.length < 2) stem = `${stem}_1`;
  if (!used.has(stem)) return stem;
  for (let n = 2; ; n++) {
    const candidate = `${stem}_${n}`;
    if (!used.has(candidate)) return candidate;
  }
}

/** Every id questions, résumé slots and screening share (they must not clash). */
export function itemIds(draft: Draft): string[] {
  const slots = (draft.resume_slots ?? []) as { id?: string }[];
  return [
    ...draft.questions.map((q) => q.id),
    ...draft.screening.map((s) => s.id),
    ...slots.map((s) => s.id ?? ""),
  ];
}

/** The 1-4 capital letters a competency's signal ids start with, e.g. "OW" in OW+1. */
export function signalPrefix(competency: Competency, draft: Draft): string {
  const existing = competency.signals[0]?.id.match(/^[A-Z]{1,4}/)?.[0];
  if (existing) return existing;
  const taken = new Set(
    draft.competencies
      .filter((c) => c !== competency)
      .flatMap((c) => c.signals.map((s) => s.id.match(/^[A-Z]{1,4}/)?.[0] ?? "")),
  );
  const letters = (competency.name || competency.id).toUpperCase().replace(/[^A-Z]/g, "");
  for (const length of [2, 3, 4]) {
    const candidate = letters.slice(0, length);
    if (candidate.length === length && !taken.has(candidate)) return candidate;
  }
  for (let n = 0; n < 26 * 26; n++) {
    const candidate = String.fromCharCode(65 + Math.floor(n / 26), 65 + (n % 26));
    if (!taken.has(candidate)) return candidate;
  }
  return "X";
}

/** Next free signal id for this competency, e.g. OW+3 or OW-2. */
export function nextSignalId(competency: Competency, draft: Draft, positive: boolean): string {
  const prefix = signalPrefix(competency, draft);
  const sign = positive ? "+" : "-";
  const used = new Set(draft.competencies.flatMap((c) => c.signals.map((s) => s.id)));
  for (let n = 1; n < 100; n++) {
    const id = `${prefix}${sign}${n}`;
    if (!used.has(id)) return id;
  }
  return `${prefix}${sign}99`;
}

export function blankCompetency(draft: Draft): Competency {
  const id = uniqueId("new_competency", draft.competencies.map((c) => c.id));
  return {
    id,
    library_ref: null,
    name: "",
    definition: "",
    weight: 10,
    must_pass: false,
    job_relatedness: "",
    signals: [],
    anchors: { below_bar: "", partially_meets: "", meets: "", exceeds: "" },
    insufficient_evidence: "",
    language_skill: false,
  };
}

export function competencyFromLibrary(
  item: LibraryCompetency,
  band: LevelBand,
  draft: Draft,
): Competency {
  const anchors = item.anchors[band] ?? Object.values(item.anchors)[0];
  return {
    id: uniqueId(item.id, draft.competencies.map((c) => c.id)),
    library_ref: `${item.family}.${item.id}@${item.version}`,
    name: item.name,
    definition: item.definition,
    weight: 10,
    must_pass: false,
    job_relatedness: "",
    signals: item.signals,
    anchors: anchors ?? { below_bar: "", partially_meets: "", meets: "", exceeds: "" },
    insufficient_evidence: item.insufficient_evidence,
    language_skill: item.language_skill,
  };
}

export function blankQuestion(draft: Draft, competencyId?: string): Question {
  return {
    id: uniqueId("new_question", itemIds(draft)),
    library_ref: null,
    competency_ids: competencyId ? [competencyId] : [],
    type: "behavioural",
    source: "recruiter",
    text: "",
    variants: [],
    must_cover: true,
    time_alloc_s: 240,
    difficulty: 2,
    probes: [],
    expected_signals: [],
  };
}

/**
 * A library question added to the plan. Its competency ids are remapped to the
 * plan's own ids (a library competency may have been added under a renamed id).
 */
export function questionFromLibrary(item: LibraryQuestion, draft: Draft): Question {
  const idByLibraryId = new Map(
    draft.competencies
      .filter((c) => c.library_ref)
      .map((c) => [c.library_ref!.split(".")[1]?.split("@")[0], c.id] as const),
  );
  return {
    id: uniqueId(item.id, itemIds(draft)),
    library_ref: `question.${item.id}@${item.version}`,
    competency_ids: item.competency_ids.map((cid) => idByLibraryId.get(cid) ?? cid),
    type: item.type,
    source: "library",
    text: item.text,
    variants: item.variants ?? [],
    must_cover: true,
    time_alloc_s: item.default_time_alloc_s,
    difficulty: item.difficulty,
    probes: item.probes ?? [],
    expected_signals: item.expected_signals ?? [],
  };
}

export function screeningFromLibrary(item: LibraryScreening, draft: Draft): ScreeningQuestion {
  return {
    id: uniqueId(item.id, itemIds(draft)),
    library_ref: `screening.${item.id}@${item.version}`,
    text: item.text,
    answer_type: item.answer_type,
    options: item.options ?? [],
    flag_if: item.flag_if ?? [],
  };
}

export function blankScreening(draft: Draft): ScreeningQuestion {
  return {
    id: uniqueId("new_screening", itemIds(draft)),
    library_ref: null,
    text: "",
    answer_type: "boolean",
    options: [],
    flag_if: [],
  };
}

/**
 * D13: rewording a library question (its text, variants or probes) makes it the
 * recruiter's own question. `library_ref` stays, recording where it was adapted from.
 * D27: the same for a question the AI wrote; its AI provenance is dropped.
 */
export function markReworded(question: Question): Question {
  if (question.ai) return { ...question, source: "recruiter", ai: null };
  return question.source === "library" ? { ...question, source: "recruiter" } : question;
}

/** D27: rewording an AI-written competency or screening question makes it the recruiter's own. */
export function dropAi<T extends { ai?: AiOrigin | null }>(item: T): T {
  return item.ai ? { ...item, ai: null } : item;
}

/** An AI-written item nobody has marked reviewed yet (each raises a publish warning). */
export function needsReview(item: { ai?: AiOrigin | null }): boolean {
  return Boolean(item.ai && !item.ai.reviewed);
}

export function moveItem<T>(items: T[], from: number, to: number): T[] {
  if (to < 0 || to >= items.length) return items;
  const next = [...items];
  const [item] = next.splice(from, 1);
  next.splice(to, 0, item as T);
  return next;
}

export function formatSeconds(seconds: number): string {
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return s ? `${m} min ${s} s` : `${m} min`;
}
