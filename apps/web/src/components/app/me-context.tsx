"use client";

import { usePathname, useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";

import type { Me, Permission } from "@interviewer/ts-client";

import { ApiError, api, call } from "@/lib/client";

type MeState = {
  me: Me;
  setMe: (me: Me) => void;
  refresh: () => Promise<void>;
  can: (permission: Permission) => boolean;
};

const MeContext = createContext<MeState | null>(null);

/**
 * Loads the signed-in person for every /app page. Not signed in -> sign-in page;
 * signed in but in no company yet -> create one (D3).
 */
export function MeProvider({ children }: { children: ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const [me, setMe] = useState<Me | null>(null);
  const [failure, setFailure] = useState<string | null>(null);

  const apply = useCallback(
    (next: Me) => {
      if (!next.active_org) router.replace("/onboarding");
      else setMe(next);
    },
    [router],
  );

  const fail = useCallback(
    (error: unknown) => {
      if (error instanceof ApiError && error.status === 401) {
        router.replace(`/login?next=${encodeURIComponent(pathname)}`);
        return;
      }
      setFailure(error instanceof Error ? error.message : "Couldn't load your account.");
    },
    [router, pathname],
  );

  const refresh = useCallback(() => call(api.GET("/v1/me")).then(apply, fail), [apply, fail]);

  useEffect(() => {
    call(api.GET("/v1/me")).then(apply, fail);
    // Load once per mount; pages call refresh() after changes that affect the account.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  if (failure) {
    return <p className="p-8 text-destructive">{failure}</p>;
  }
  if (!me) {
    return <p className="p-8 text-muted-foreground">Loading…</p>;
  }
  const can = (permission: Permission) => me.permissions.includes(permission);
  return <MeContext value={{ me, setMe, refresh, can }}>{children}</MeContext>;
}

export function useMe(): MeState {
  const value = useContext(MeContext);
  if (!value) throw new Error("useMe must be used inside MeProvider");
  return value;
}
