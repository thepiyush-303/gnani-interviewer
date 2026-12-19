import { Suspense } from "react";

import { Verify } from "@/components/auth/verify";

export default function VerifyPage() {
  return (
    <Suspense>
      <Verify />
    </Suspense>
  );
}
