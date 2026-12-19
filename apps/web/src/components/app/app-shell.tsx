"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import type { ReactNode } from "react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { api, call, errorMessage } from "@/lib/client";
import { ROLE_LABEL } from "@/lib/labels";

import { MeProvider, useMe } from "./me-context";

export function AppShell({ children }: { children: ReactNode }) {
  return (
    <MeProvider>
      <Frame>{children}</Frame>
    </MeProvider>
  );
}

function Frame({ children }: { children: ReactNode }) {
  const { me, can, setMe } = useMe();
  const pathname = usePathname();
  const router = useRouter();
  const org = me.active_org!;

  const nav = [
    { href: "/app", label: "Interviews", show: true },
    { href: "/app/team", label: "Team", show: true },
    { href: "/app/audit", label: "Audit log", show: can("audit.read") },
    { href: "/app/settings", label: "Settings", show: true },
  ].filter((item) => item.show);

  async function switchTo(orgId: string) {
    try {
      setMe(await call(api.POST("/v1/auth/active-org", { body: { org_id: orgId } })));
      router.push("/app");
    } catch (error) {
      toast.error(errorMessage(error));
    }
  }

  async function signOut() {
    try {
      await call(api.POST("/v1/auth/logout"));
    } finally {
      router.replace("/login");
    }
  }

  return (
    <div className="flex min-h-full flex-1 flex-col">
      <header className="border-b bg-background">
        <div className="mx-auto flex w-full max-w-6xl items-center gap-6 px-6 py-3">
          <Link href="/app" className="font-semibold tracking-tight">
            Interviewer
          </Link>
          <nav className="flex items-center gap-1">
            {nav.map((item) => {
              const active =
                item.href === "/app" ? pathname === "/app" || pathname.startsWith("/app/interviews") : pathname.startsWith(item.href);
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  className={`rounded-md px-3 py-1.5 text-sm ${active ? "bg-muted font-medium" : "text-muted-foreground hover:text-foreground"}`}
                >
                  {item.label}
                </Link>
              );
            })}
          </nav>
          <div className="ml-auto flex items-center gap-3">
            {me.is_demo && <Badge variant="secondary">Demo session</Badge>}
            <DropdownMenu>
              <DropdownMenuTrigger render={<Button variant="outline" size="sm" />}>
                {org.name}
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="w-64">
                <DropdownMenuGroup>
                  <DropdownMenuLabel>Your companies</DropdownMenuLabel>
                  {me.orgs.map((o) => (
                    <DropdownMenuItem key={o.id} disabled={o.id === org.id} onClick={() => switchTo(o.id)}>
                      <span className="flex-1">{o.name}</span>
                      <span className="text-xs text-muted-foreground">{ROLE_LABEL[o.role]}</span>
                    </DropdownMenuItem>
                  ))}
                </DropdownMenuGroup>
                <DropdownMenuSeparator />
                <DropdownMenuItem onClick={() => router.push("/onboarding?another=1")}>
                  Create another company
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
            <DropdownMenu>
              <DropdownMenuTrigger render={<Button variant="ghost" size="sm" />}>
                {me.user.name ?? me.user.email}
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="w-64">
                <DropdownMenuGroup>
                  <DropdownMenuLabel>
                    {me.user.email}
                    <div className="text-xs font-normal text-muted-foreground">
                      {ROLE_LABEL[org.role]} at {org.name}
                    </div>
                  </DropdownMenuLabel>
                </DropdownMenuGroup>
                <DropdownMenuSeparator />
                <DropdownMenuItem onClick={signOut}>Sign out</DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        </div>
      </header>
      {/* Pages start fresh when the person switches company. */}
      <main key={me.active_org?.id} className="mx-auto w-full max-w-6xl flex-1 px-6 py-8">
        {children}
      </main>
    </div>
  );
}
