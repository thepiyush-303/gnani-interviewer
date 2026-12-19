import { Suspense } from "react";

import { Onboarding } from "@/components/auth/onboarding";

export default function OnboardingPage() {
  return (
    <Suspense>
      <Onboarding />
    </Suspense>
  );
}
