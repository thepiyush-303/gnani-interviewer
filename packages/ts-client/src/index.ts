/**
 * Typed client for the interviewer API.
 *
 * `schema.ts` is generated from `openapi.json` (`make gen`), which is generated from
 * the FastAPI app, whose plan types come from the Pydantic models in
 * `interviewer_common` (ADR 0003). Never edit `schema.ts` by hand: `make check-gen`
 * fails when it drifts from the Python source.
 */
import createClient from "openapi-fetch";

import type { components, paths } from "./schema";

export type { components, paths } from "./schema";

type Schemas = components["schemas"];

// Interview Plan v1 (decisions.md Q1)
export type InterviewPlan = Schemas["InterviewPlan"];
export type PlanRole = Schemas["Role"];
export type Competency = Schemas["Competency"];
export type Signal = Schemas["Signal"];
export type Anchors = Schemas["Anchors"];
export type Question = Schemas["Question"];
export type Probe = Schemas["Probe"];
export type ScreeningQuestion = Schemas["ScreeningQuestion"];
export type InterviewSettings = Schemas["InterviewSettings"];
export type RoleFamily = Schemas["RoleFamily"];
export type RoleLevel = Schemas["RoleLevel"];
export type LevelBand = Schemas["LevelBand"];
export type QuestionType = Schemas["QuestionType"];
export type ProbeType = Schemas["ProbeType"];
export type DoNotConsider = Schemas["DoNotConsider"];
export type ScreeningAnswerType = Schemas["ScreeningAnswerType"];

// Checks
export type ValidationReport = Schemas["ValidationReport"];
export type Issue = Schemas["Issue"];

// Starter library
export type LibraryTemplate = Schemas["LibraryTemplate"];
export type LibraryCompetency = Schemas["LibraryCompetency"];
export type LibraryQuestion = Schemas["LibraryQuestion"];
export type LibraryScreening = Schemas["LibraryScreening"];
export type PlanMeta = Schemas["PlanMeta"];

// Accounts and team (decisions.md Q15)
export type Me = Schemas["MeOut"];
export type OrgMembership = Schemas["OrgMembershipOut"];
export type MemberRole = Schemas["MemberRole"];
export type Permission = Schemas["Permission"];
export type AuthConfig = Schemas["AuthConfigOut"];
export type MagicLinkInfo = Schemas["MagicLinkInfo"];
export type Org = Schemas["OrgOut"];
export type Member = Schemas["MemberOut"];
export type Invite = Schemas["InviteOut"];
export type InviteInfo = Schemas["InviteInfo"];
export type OutboxEmail = Schemas["OutboxEmail"];

// Interviews
export type InterviewSummary = Schemas["InterviewSummary"];
export type InterviewDetail = Schemas["InterviewDetail"];
export type SaveDraftOut = Schemas["SaveDraftOut"];
export type VersionSummary = Schemas["VersionSummary"];
export type VersionDetail = Schemas["VersionDetail"];
export type ApiErrorDetail = Schemas["ApiErrorDetail"];

// AI assistant (decisions.md Q16)
export type AiOrigin = Schemas["AiOrigin"];
export type AssistantStatus = Schemas["AssistantStatus"];
export type AssistantRun = Schemas["AssistantRun"];
export type RunChange = Schemas["RunChange"];
export type JdFinding = Schemas["JdFinding"];
export type JdTermCategory = Schemas["JdTermCategory"];
export type AiJdFinding = Schemas["AiJdFinding"];
export type JdAnalysis = Schemas["JdAnalysis"];
export type ApplyOut = Schemas["ApplyOut"];

// Candidates (decisions.md Q18)
export type LinkRules = Schemas["LinkRules"];
export type CandidatesList = Schemas["CandidatesOut"];
export type CandidateRow = Schemas["CandidateOut"];
export type CandidateStatus = Schemas["CandidateOut"]["status"];
export type CandidateRequestRow = Schemas["RequestOut"];
export type AccommodationOption = NonNullable<Schemas["RequestOut"]["options"]>[number];
export type CandidateView = Schemas["CandidateView"];
export type CandidatePrefs = Schemas["CandidatePrefs"];
export type CandidateNotice = Schemas["NoticeOut"];
export type PublicInterview = Schemas["PublicInterviewOut"];

// Voice interview (decisions.md Q19)
export type RoomPass = Schemas["JoinOut"];
export type CandidateSession = Schemas["SessionOut"];

// Recording and review (decisions.md Q20)
export type AttemptSummary = Schemas["AttemptSummary"];
export type SessionDetail = Schemas["SessionDetail"];
export type TranscriptLine = Schemas["TranscriptLine"];
export type RecordingInfo = Schemas["RecordingOut"];
export type SessionHealth = Schemas["HealthOut"];
export type LatencySummary = Schemas["LatencySummary"];

// Scorecard, integrity notes and decisions (DEMO_PLAN.md D4-D5)
export type SessionReviewData = Schemas["ReviewOut"];
export type Scorecard = Schemas["Scorecard"];
export type CompetencyScore = Schemas["CompetencyScore"];
export type Evidence = Schemas["Evidence"];
export type ScorePoint = Schemas["Point"];
export type IntegrityFlag = Schemas["FlagOut"];
export type ScoreOverrideRow = Schemas["OverrideOut"];
export type Band = NonNullable<Schemas["ReviewOut"]["band"]>;

// Audit
export type AuditEntry = Schemas["AuditEntry"];
export type AuditPage = Schemas["AuditPage"];

export type ApiClient = ReturnType<typeof createApiClient>;

export function createApiClient(baseUrl: string, init?: { fetch?: typeof fetch }) {
  return createClient<paths>({ baseUrl, ...init });
}
