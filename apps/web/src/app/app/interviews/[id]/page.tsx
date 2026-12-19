import { Suspense } from "react";

import { InterviewEditorPage } from "@/components/interviews/editor/interview-editor";

// Signed-in pages wait for the current user, which is only known in the browser, so
// Next.js can't check them for instant navigation (decisions.md D35).
export const instant = false;

export default function InterviewPage() {
  return (
    <Suspense>
      <InterviewEditorPage />
    </Suspense>
  );
}
