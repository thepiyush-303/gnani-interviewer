"use client";

import type { ReactNode } from "react";

import type { VersionSummary } from "@interviewer/ts-client";

import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

import { CompetenciesTab } from "./competencies-tab";
import { useEditor, type TabId } from "./context";
import { QuestionsTab } from "./questions-tab";
import { ReviewTab, tabForPath } from "./review-tab";
import { RoleTab } from "./role-tab";
import { ScreeningTab } from "./screening-tab";
import { SettingsTab } from "./settings-tab";

const TABS: { id: TabId; label: string }[] = [
  { id: "role", label: "Role" },
  { id: "competencies", label: "Competencies" },
  { id: "questions", label: "Questions" },
  { id: "screening", label: "Screening" },
  { id: "settings", label: "Settings" },
  { id: "review", label: "Review" },
];

/** The section editor (decisions.md Q15, D6). Read-only for frozen versions and viewers. */
export function PlanTabs({
  tab,
  onTab,
  interviewId,
  versions,
  candidates,
}: {
  tab: TabId;
  onTab: (tab: TabId) => void;
  interviewId?: string;
  versions?: VersionSummary[];
  /** The Candidates tab (decisions.md Q18); only on the live interview, not on frozen versions. */
  candidates?: ReactNode;
}) {
  const { issues } = useEditor();
  const errorsIn = (id: TabId) =>
    issues.filter((i) => i.severity === "error" && (id === "review" || tabForPath(i.path) === id)).length;

  return (
    <Tabs value={tab} onValueChange={(value) => onTab(value as TabId)}>
      <TabsList className="flex-wrap">
        {TABS.map(({ id, label }) => {
          const errors = errorsIn(id);
          return (
            <TabsTrigger key={id} value={id}>
              {label}
              {errors > 0 && (
                <span className="ml-1 rounded-full bg-destructive/15 px-1.5 text-xs text-destructive">{errors}</span>
              )}
            </TabsTrigger>
          );
        })}
        {candidates && <TabsTrigger value="candidates">Candidates</TabsTrigger>}
      </TabsList>
      <div className="pt-4">
        <TabsContent value="role">
          <RoleTab />
        </TabsContent>
        <TabsContent value="competencies">
          <CompetenciesTab />
        </TabsContent>
        <TabsContent value="questions">
          <QuestionsTab />
        </TabsContent>
        <TabsContent value="screening">
          <ScreeningTab />
        </TabsContent>
        <TabsContent value="settings">
          <SettingsTab />
        </TabsContent>
        <TabsContent value="review">
          <ReviewTab interviewId={interviewId} versions={versions} />
        </TabsContent>
        {candidates && <TabsContent value="candidates">{candidates}</TabsContent>}
      </div>
    </Tabs>
  );
}
