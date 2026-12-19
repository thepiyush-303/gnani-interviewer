import { Suspense } from "react";

import { AcceptInvite } from "@/components/auth/accept-invite";

export default function InvitePage() {
  return (
    <Suspense>
      <AcceptInvite />
    </Suspense>
  );
}
