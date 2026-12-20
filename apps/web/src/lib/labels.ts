import type {
  AccommodationOption,
  Band,
  CandidateRequestRow,
  CandidateStatus,
  DoNotConsider,
  MemberRole,
  ProbeType,
  QuestionType,
  RoleFamily,
  RoleLevel,
  ScreeningAnswerType,
  SessionDetail,
} from "@interviewer/ts-client";

export const ROLE_LABEL: Record<MemberRole, string> = {
  admin: "Admin",
  recruiter: "Recruiter",
  hiring_manager: "Hiring Manager",
  viewer: "Viewer / Auditor",
};

export const FAMILY_LABEL: Record<RoleFamily, string> = {
  software_engineering: "Software engineering",
  customer_support: "Customer support",
  campus_fresher: "Campus freshers",
};

export const LEVEL_LABEL: Record<RoleLevel, string> = {
  sde1: "SDE-1",
  sde2: "SDE-2",
  sde3: "SDE-3",
  support_l1: "Support L1",
  support_l2: "Support L2",
  fresher: "Fresher",
};

export const QUESTION_TYPE_LABEL: Record<QuestionType, string> = {
  behavioural: "Behavioural (past experience)",
  situational: "Situational (what would you do)",
  technical_verbal: "Technical, spoken",
  project_deep_dive: "Project deep dive",
  motivation: "Motivation",
};

export const PROBE_TYPE_LABEL: Record<ProbeType, string> = {
  ownership: "Ownership",
  specificity: "Specificity",
  outcome: "Outcome",
  reasoning: "Reasoning",
  trade_off: "Trade-off",
  follow_through: "Follow-through",
  clarify: "Clarify",
  scaffold: "Scaffold (help a stuck candidate)",
};

export const DO_NOT_CONSIDER_LABEL: Record<DoNotConsider, string> = {
  accent: "Accent",
  grammar: "Grammar",
  filler_words: "Filler words",
  answer_length: "Answer length",
  tone_of_voice: "Tone of voice",
  pace: "Pace",
  nervousness: "Nervousness",
  vocabulary: "Vocabulary",
};

export const ANSWER_TYPE_LABEL: Record<ScreeningAnswerType, string> = {
  enum: "Pick one",
  boolean: "Yes / no",
  number: "Number",
  text: "Free text",
};

export const ANCHOR_LEVELS = [
  { field: "below_bar", label: "Level 1 · Below bar" },
  { field: "partially_meets", label: "Level 2 · Partially meets" },
  { field: "meets", label: "Level 3 · Meets" },
  { field: "exceeds", label: "Level 4 · Exceeds" },
] as const;

export const CANDIDATE_STATUS_LABEL: Record<CandidateStatus, string> = {
  invited: "Invited",
  opened: "Opened the link",
  consented: "Gave consent",
  ready: "Ready to start",
  started: "Started",
  requested_alternative: "Asked for another format",
  under_18: "Not 18 or older",
  expired: "Link expired",
  revoked: "Link withdrawn",
};

export const REQUEST_KIND_LABEL: Record<CandidateRequestRow["kind"], string> = {
  other_format: "Another format",
  accommodation: "Accommodation",
  under_18: "Under 18: needs a person",
};

export const ACCOMMODATION_LABEL: Record<AccommodationOption, string> = {
  extra_time: "Extra time",
  text_interview: "A written (text) interview instead of voice",
  human_interviewer: "A person instead of the AI",
  schedule: "A different deadline or time",
};

export const SESSION_STATUS_LABEL: Record<SessionDetail["status"], string> = {
  created: "Not joined",
  live: "In progress",
  completed: "Completed",
  ended_by_candidate: "Ended early by the candidate",
  interrupted: "Interrupted",
  failed: "Failed",
};

/** Why an attempt ended, in plain words. Unknown reasons are shown as they are. */
export const END_REASON_LABEL: Record<string, string> = {
  finished: "All questions answered",
  time_cap: "Reached the planned time",
  hard_time_cap: "Ran well over time",
  ended_by_candidate: "The candidate chose to end",
  candidate_left: "The candidate left or lost connection",
  worker_lost: "The AI interviewer stopped responding",
  error: "Something went wrong on our side",
  CONNECTION_TIMEOUT: "The candidate's connection dropped",
  CLIENT_INITIATED: "The candidate closed the page",
};

/** `m:ss` (or `h:mm:ss`) from milliseconds. */
export function formatClock(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = String(total % 60).padStart(2, "0");
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${s}` : `${m}:${s}`;
}

export function formatDate(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

/** The scorecard's recommendation, in plain words (DEMO_PLAN.md D4). A person still decides. */
export const BAND_LABEL: Record<Band, string> = {
  strong_advance: "Strong advance",
  advance: "Advance",
  borderline: "Borderline",
  do_not_advance: "Do not advance",
  incomplete: "Not enough evidence",
};

export const BAND_VARIANT: Record<Band, "success" | "secondary" | "warning" | "destructive" | "outline"> = {
  strong_advance: "success",
  advance: "success",
  borderline: "warning",
  do_not_advance: "destructive",
  incomplete: "outline",
};

export const DECISION_LABEL: Record<"advance" | "hold" | "reject", string> = {
  advance: "Advanced",
  hold: "On hold",
  reject: "Rejected",
};

/** The anchor scale used by every competency (1–4). */
export const SCORE_LEVEL_LABEL: Record<number, string> = {
  1: "1 · No evidence",
  2: "2 · Basic",
  3: "3 · Solid",
  4: "4 · Strong",
};
