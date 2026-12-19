import type { Metadata } from "next";
import { Suspense } from "react";

import { ApplyForm } from "@/components/candidate/apply-form";

export const metadata: Metadata = {
  title: "Sign up for an interview",
  robots: { index: false, follow: false },
};

export default function ApplyPage() {
  return (
    <Suspense>
      <ApplyForm />
    </Suspense>
  );
}
