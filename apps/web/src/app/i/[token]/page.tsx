import type { Metadata } from "next";
import { Suspense } from "react";

import { CandidateFlow } from "@/components/candidate/candidate-flow";

// The link is the candidate's key: keep it out of search engines and Referer headers.
export const metadata: Metadata = {
  title: "Your interview",
  robots: { index: false, follow: false },
  referrer: "no-referrer",
};

export default function CandidatePage() {
  return (
    <Suspense>
      <CandidateFlow />
    </Suspense>
  );
}
