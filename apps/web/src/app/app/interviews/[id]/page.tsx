import { Suspense } from "react";

import { InterviewEditorPage } from "@/components/interviews/editor/interview-editor";

export default function InterviewPage() {
  return (
    <Suspense>
      <InterviewEditorPage />
    </Suspense>
  );
}
