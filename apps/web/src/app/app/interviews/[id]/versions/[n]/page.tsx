import { Suspense } from "react";

import { VersionView } from "@/components/interviews/version-view";

export default function VersionPage() {
  return (
    <Suspense>
      <VersionView />
    </Suspense>
  );
}
