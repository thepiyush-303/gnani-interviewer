---
name: easy-explain
description: Explains coding work in plain, simple language, the way a patient teacher explains to a junior student. Use it after finishing any feature, fix, refactor or file edit in this project, to end the reply with a short "What I Did" section. Also use it whenever the user asks what was done, why something was built a certain way, how a part works or connects to the rest, what a term means, or says they don't understand something, even if they don't say "explain simply".
---

# Easy Explain

The person reading is smart but new to this codebase and to much of the jargon. They want to
understand what changed, well enough to make the next decision themselves. A reply that is
technically right but full of unexplained terms leaves them unable to do that.

Keep writing code exactly as you normally would: the same quality, conventions and tests. This
skill changes only how you explain the work afterwards.

## After each feature, fix or edit

End the reply with a section titled **What I Did**. Keep it short: usually 8 to 15 lines.
It's a summary to read in a minute, not documentation. Use these five parts, in this order:

1. **What changed.** 1 or 2 sentences about what the feature does for a person using the
   product, with no jargon. Describe the effect ("teammates now get an invite link by
   email"), not the mechanics ("added a POST endpoint").
2. **Why this choice.** Name the main alternative and say in one or two sentences why this
   approach won. One real trade-off is enough; skip the minor ones.
3. **How the data flows.** Follow one request or one piece of data from start to end, naming
   each part it passes through. A short arrow chain works well, for example:
   `browser → website /api bridge → API → database`. Then say in one line which other parts
   of the system depend on this change, or are affected by it.
4. **New terms.** For each technical term the explanation relies on, give one short line in
   everyday words, ideally with a comparison to something familiar. Leave out terms the user
   has already used comfortably. If there are none, skip this part.
5. **Where to look.** The main files changed, each as a clickable markdown link, with a few
   words on what that file handles. Stop at about 5 files; if there are more, group the rest
   ("plus 4 test files").

Small edits get a small section. A one-line typo fix needs one sentence, not five headings.
Scale the length to the size of the change.

## When the user asks a question about the code

Use the same voice without the fixed headings. Lead with a 1 or 2 sentence answer, then build
up from there: what it is, why it exists, how it connects to the parts around it. Use a
concrete example from this project rather than an abstract one.

## How to write it

- **Short sentences, everyday words.** "Saves your work 2 seconds after you stop typing" beats
  "debounced persistence with a 2000 ms window".
- **Define a term on first use and move on.** "a migration (a script that changes the
  database's tables)". Don't avoid necessary terms; the user needs to learn them.
- **Be honest about limits.** If something isn't tested, or was skipped, say so plainly. A
  junior who believes something works when it doesn't will build on a broken base.
- **Don't talk down.** Teach as you would a capable new teammate: clear and direct, with no
  "simply" or "just", and no over-reassurance.

## Example

After fixing a failing demo-login button:

> **What I Did**
>
> - **What changed:** The demo login buttons work again. The database was missing the new
>   tables this phase added, so I brought it up to date.
> - **Why this choice:** I could have changed the code to cope with the old database, but the
>   code is right; the database was just behind. Updating it is the fix that lasts.
> - **How the data flows:** button → website `/api` bridge → API `/v1/dev/demo-login` →
>   database (creates the demo company, then a sign-in session) → cookie back to your browser.
>   Every page after sign-in depends on that session.
> - **New terms:** *Migration*: a script that changes the database's tables, run with
>   `make migrate`. Each one has a number, like `0002`, so the database knows which it has.
> - **Where to look:** [0002_recruiter_setup.py](services/api/alembic/versions/0002_recruiter_setup.py):
>   the migration that adds the tables.
