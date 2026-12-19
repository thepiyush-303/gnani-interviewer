"use client";

import { useState, type ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";

export type PickerItem = {
  key: string;
  title: string;
  description?: ReactNode;
  group?: string;
  added?: boolean;
};

/** A searchable list of library items to add to the plan. */
export function LibraryPicker({
  open,
  onOpenChange,
  title,
  description,
  items,
  onPick,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description?: string;
  items: PickerItem[];
  onPick: (key: string) => void;
}) {
  const [query, setQuery] = useState("");
  const q = query.trim().toLowerCase();
  const shown = items.filter(
    (item) => !q || item.title.toLowerCase().includes(q) || item.group?.toLowerCase().includes(q),
  );
  const groups = [...new Set(shown.map((i) => i.group ?? ""))];

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          {description && <DialogDescription>{description}</DialogDescription>}
        </DialogHeader>
        <Input placeholder="Search" value={query} onChange={(e) => setQuery(e.target.value)} />
        {shown.length === 0 && <p className="text-sm text-muted-foreground">Nothing matches.</p>}
        {groups.map((group) => (
          <div key={group} className="flex flex-col gap-2">
            {group && <h3 className="text-xs font-medium tracking-wide text-muted-foreground uppercase">{group}</h3>}
            {shown
              .filter((i) => (i.group ?? "") === group)
              .map((item) => (
                <div key={item.key} className="flex items-start gap-3 rounded-lg border p-3">
                  <div className="flex-1">
                    <p className="text-sm font-medium">{item.title}</p>
                    {item.description && <div className="mt-1 text-xs text-muted-foreground">{item.description}</div>}
                  </div>
                  {item.added ? (
                    <Badge variant="secondary">Added</Badge>
                  ) : (
                    <Button size="sm" variant="outline" onClick={() => onPick(item.key)}>
                      Add
                    </Button>
                  )}
                </div>
              ))}
          </div>
        ))}
      </DialogContent>
    </Dialog>
  );
}
