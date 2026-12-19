"use client";

import { createContext, useContext } from "react";

import type {
  Issue,
  LevelBand,
  LibraryCompetency,
  LibraryQuestion,
  LibraryScreening,
  PlanMeta,
} from "@interviewer/ts-client";

import type { Draft } from "@/lib/plan-draft";

export type Library = {
  competencies: LibraryCompetency[];
  questions: LibraryQuestion[];
  screening: LibraryScreening[];
};

/** Interview fields that live next to the plan, not inside it. */
export type OuterFields = { department: string; job_description: string };

export type TabId = "role" | "competencies" | "questions" | "screening" | "settings" | "review" | "candidates";

export type EditorState = {
  draft: Draft;
  /** Apply a change to a copy of the draft (then autosave picks it up). */
  edit: (change: (draft: Draft) => void) => void;
  fields: OuterFields;
  setField: (name: keyof OuterFields, value: string) => void;
  readOnly: boolean;
  issues: Issue[];
  meta: PlanMeta;
  library: Library;
  goTo: (tab: TabId) => void;
};

export const EditorContext = createContext<EditorState | null>(null);

export function useEditor(): EditorState {
  const value = useContext(EditorContext);
  if (!value) throw new Error("useEditor must be used inside EditorContext");
  return value;
}

export function useBand(): LevelBand | undefined {
  const { draft, meta } = useEditor();
  const level = draft.role.level;
  return level ? meta.level_band[level] : undefined;
}
