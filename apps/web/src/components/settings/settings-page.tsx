"use client";

import { useState, type FormEvent } from "react";
import { toast } from "sonner";

import { useMe } from "@/components/app/me-context";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, call, errorMessage } from "@/lib/client";
import { ROLE_LABEL } from "@/lib/labels";

export function SettingsPage() {
  const { me, setMe } = useMe();
  const [name, setName] = useState(me.user.name ?? "");
  const [busy, setBusy] = useState(false);

  async function saveName(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    try {
      setMe(await call(api.PATCH("/v1/me", { body: { name } })));
      toast.success("Your name was saved.");
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex max-w-2xl flex-col gap-6">
      <h1 className="text-2xl font-semibold tracking-tight">Settings</h1>
      <Card>
        <CardHeader>
          <CardTitle className="text-base">You</CardTitle>
          <CardDescription>
            {me.user.email} · {me.active_org ? ROLE_LABEL[me.active_org.role] : ""} in {me.active_org?.name}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={saveName} className="flex items-end gap-3">
            <div className="flex flex-1 flex-col gap-1.5">
              <Label htmlFor="my-name">Your name</Label>
              <Input id="my-name" required maxLength={80} value={name} onChange={(e) => setName(e.target.value)} />
            </div>
            <Button type="submit" disabled={busy}>
              Save
            </Button>
          </form>
        </CardContent>
      </Card>
      <CompanyCard key={me.active_org?.id} />
    </div>
  );
}

function CompanyCard() {
  const { me, can, refresh } = useMe();
  const [company, setCompany] = useState(me.active_org?.name ?? "");
  const [busy, setBusy] = useState(false);

  async function saveCompany(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    try {
      await call(api.PATCH("/v1/org", { body: { name: company } }));
      await refresh();
      toast.success("Company name was saved.");
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Company</CardTitle>
        <CardDescription>{can("org.manage") ? "Only Admins can change this." : "Ask an Admin to change this."}</CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={saveCompany} className="flex items-end gap-3">
          <div className="flex flex-1 flex-col gap-1.5">
            <Label htmlFor="company-name">Company name</Label>
            <Input
              id="company-name"
              required
              minLength={2}
              maxLength={80}
              value={company}
              disabled={!can("org.manage")}
              onChange={(e) => setCompany(e.target.value)}
            />
          </div>
          {can("org.manage") && (
            <Button type="submit" disabled={busy}>
              Save
            </Button>
          )}
        </form>
      </CardContent>
    </Card>
  );
}
