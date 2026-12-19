"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { toast } from "sonner";

import type { Invite, Member, MemberRole } from "@interviewer/ts-client";

import { useMe } from "@/components/app/me-context";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NativeSelect } from "@/components/ui/native-select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, call, errorMessage } from "@/lib/client";
import { ROLE_LABEL, formatDate } from "@/lib/labels";

const ROLES = Object.keys(ROLE_LABEL) as MemberRole[];

const ROLE_HELP: Record<MemberRole, string> = {
  admin: "Everything, including team and company settings.",
  recruiter: "Create, edit, publish and close interviews.",
  hiring_manager: "View interviews (approvals and decisions come later).",
  viewer: "Read-only, including the audit log.",
};

export function TeamPage() {
  const { me, can } = useMe();
  const manage = can("team.manage");
  const [members, setMembers] = useState<Member[] | null>(null);
  const [invites, setInvites] = useState<Invite[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<MemberRole>("recruiter");
  const [busy, setBusy] = useState(false);

  const load = useCallback(
    () =>
      Promise.all([call(api.GET("/v1/team/members")), call(api.GET("/v1/team/invites"))]).then(
        ([m, i]) => {
          setMembers(m);
          setInvites(i);
        },
        (e) => setError(errorMessage(e)),
      ),
    [],
  );

  useEffect(() => {
    load();
  }, [load]);

  async function changeRole(member: Member, next: MemberRole) {
    try {
      await call(api.PATCH("/v1/team/members/{user_id}", { params: { path: { user_id: member.user_id } }, body: { role: next } }));
      toast.success(`${member.email} is now ${ROLE_LABEL[next]}.`);
      await load();
    } catch (e) {
      toast.error(errorMessage(e));
    }
  }

  async function removeMember(member: Member) {
    if (!window.confirm(`Remove ${member.email} from ${me.active_org?.name}? They lose access immediately.`)) return;
    try {
      await call(api.DELETE("/v1/team/members/{user_id}", { params: { path: { user_id: member.user_id } } }));
      toast.success(`${member.email} was removed.`);
      await load();
    } catch (e) {
      toast.error(errorMessage(e));
    }
  }

  async function invite(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    try {
      await call(api.POST("/v1/team/invites", { body: { email, role } }));
      toast.success(`Invitation sent to ${email}.`, me.is_demo ? { description: "In development it appears in the developer outbox." } : undefined);
      setEmail("");
      await load();
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  async function revoke(item: Invite) {
    try {
      await call(api.DELETE("/v1/team/invites/{invite_id}", { params: { path: { invite_id: item.id } } }));
      toast.success(`Invitation for ${item.email} withdrawn.`);
      await load();
    } catch (e) {
      toast.error(errorMessage(e));
    }
  }

  return (
    <div className="flex flex-col gap-8">
      <h1 className="text-2xl font-semibold tracking-tight">Team</h1>
      {error && <p className="text-sm text-destructive">{error}</p>}

      <section className="flex flex-col gap-3">
        <h2 className="font-medium">Members</h2>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Person</TableHead>
              <TableHead>Role</TableHead>
              <TableHead>Joined</TableHead>
              {manage && <TableHead />}
            </TableRow>
          </TableHeader>
          <TableBody>
            {members?.map((m) => {
              const self = m.user_id === me.user.id;
              return (
                <TableRow key={m.user_id}>
                  <TableCell>
                    <div className="font-medium">
                      {m.name ?? m.email}
                      {self && <span className="ml-2 text-xs text-muted-foreground">(you)</span>}
                    </div>
                    {m.name && <div className="text-xs text-muted-foreground">{m.email}</div>}
                  </TableCell>
                  <TableCell>
                    {manage && !self ? (
                      <NativeSelect
                        size="sm"
                        value={m.role}
                        aria-label={`Role for ${m.email}`}
                        onChange={(e) => void changeRole(m, e.target.value as MemberRole)}
                      >
                        {ROLES.map((r) => (
                          <option key={r} value={r}>
                            {ROLE_LABEL[r]}
                          </option>
                        ))}
                      </NativeSelect>
                    ) : (
                      ROLE_LABEL[m.role]
                    )}
                  </TableCell>
                  <TableCell className="text-sm text-muted-foreground">{formatDate(m.joined_at)}</TableCell>
                  {manage && (
                    <TableCell className="text-right">
                      {!self && (
                        <Button variant="ghost" size="sm" onClick={() => void removeMember(m)}>
                          Remove
                        </Button>
                      )}
                    </TableCell>
                  )}
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
        {manage && (
          <p className="text-xs text-muted-foreground">
            You can&apos;t change your own role or remove yourself here, so a company is never left without an Admin by accident.
          </p>
        )}
      </section>

      {manage && (
        <section className="flex max-w-2xl flex-col gap-3">
          <h2 className="font-medium">Invite someone</h2>
          <form onSubmit={invite} className="flex flex-wrap items-end gap-3">
            <div className="flex min-w-60 flex-1 flex-col gap-1.5">
              <Label htmlFor="invite-email">Work email</Label>
              <Input id="invite-email" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
            </div>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="invite-role">Role</Label>
              <NativeSelect id="invite-role" value={role} onChange={(e) => setRole(e.target.value as MemberRole)}>
                {ROLES.map((r) => (
                  <option key={r} value={r}>
                    {ROLE_LABEL[r]}
                  </option>
                ))}
              </NativeSelect>
            </div>
            <Button type="submit" disabled={busy}>
              {busy ? "Sending…" : "Send invitation"}
            </Button>
          </form>
          <p className="text-xs text-muted-foreground">
            {ROLE_LABEL[role]}: {ROLE_HELP[role]} The invitation link works for 7 days, only for this email.
          </p>
        </section>
      )}

      <section className="flex flex-col gap-3">
        <h2 className="font-medium">Pending invitations</h2>
        {invites.length === 0 ? (
          <p className="text-sm text-muted-foreground">None.</p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Email</TableHead>
                <TableHead>Role</TableHead>
                <TableHead>Invited by</TableHead>
                <TableHead>Expires</TableHead>
                {manage && <TableHead />}
              </TableRow>
            </TableHeader>
            <TableBody>
              {invites.map((i) => (
                <TableRow key={i.id}>
                  <TableCell>{i.email}</TableCell>
                  <TableCell>{ROLE_LABEL[i.role]}</TableCell>
                  <TableCell className="text-sm text-muted-foreground">{i.invited_by_email ?? "—"}</TableCell>
                  <TableCell className="text-sm text-muted-foreground">{formatDate(i.expires_at)}</TableCell>
                  {manage && (
                    <TableCell className="text-right">
                      <Button variant="ghost" size="sm" onClick={() => void revoke(i)}>
                        Withdraw
                      </Button>
                    </TableCell>
                  )}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </section>
    </div>
  );
}
