"use client";

import { ArrowUp } from "lucide-react";
import { useState, type FormEvent, type KeyboardEvent } from "react";

import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";

const EXAMPLES = ["Make it 30 minutes", "Add a question about debugging", "Make it more senior"];

/** Ask for a change in plain words; the answer arrives as suggestions to review. */
export function ChatBox({
  disabled,
  disabledReason,
  onSend,
}: {
  disabled: boolean;
  disabledReason?: string;
  onSend: (message: string) => Promise<boolean>;
}) {
  const [message, setMessage] = useState("");
  const [sending, setSending] = useState(false);
  const text = message.trim();

  async function send(event?: FormEvent) {
    event?.preventDefault();
    if (disabled || sending || text.length < 2) return;
    setSending(true);
    if (await onSend(text)) setMessage("");
    setSending(false);
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void send();
    }
  }

  return (
    <form onSubmit={send} className="flex flex-col gap-2">
      <div className="relative">
        <Textarea
          rows={2}
          maxLength={2000}
          value={message}
          disabled={disabled}
          onChange={(e) => setMessage(e.target.value)}
          onKeyDown={onKeyDown}
          placeholder={disabledReason ?? "Ask for a change, e.g. “Add a question on teamwork”"}
          aria-label="Ask the assistant for a change"
          className="min-h-20 pr-12"
        />
        <Button
          type="submit"
          size="icon-sm"
          className="absolute right-2 bottom-2"
          disabled={disabled || sending || text.length < 2}
          aria-label="Send"
        >
          <ArrowUp />
        </Button>
      </div>
      {!disabled && !message && (
        <div className="flex flex-wrap gap-1.5">
          {EXAMPLES.map((example) => (
            <button
              key={example}
              type="button"
              onClick={() => setMessage(example)}
              className="rounded-full border border-border px-2.5 py-0.5 text-xs text-muted-foreground transition-colors hover:text-foreground"
            >
              {example}
            </button>
          ))}
        </div>
      )}
      <p className="text-micro text-muted-foreground">Enter to send · Shift+Enter for a new line</p>
    </form>
  );
}
