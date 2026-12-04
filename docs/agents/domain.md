# Domain Docs

How the engineering skills should consume this repo's domain documentation when exploring the codebase.

## Before exploring, read these

- **`GLOSSARY.md`** at the repo root.
- **`docs/adr/0001-key-design-decisions.md`** for the recording pipeline and
  **`docs/adr/0002-debate-judge-decisions.md`** for the debate judge: every key decision
  lives in one of these two files. Read the entries that touch the area you're about to
  work in. A changed decision replaces its entry in place of a new ADR file.

## Use the glossary's vocabulary

When your output names a domain concept (in an issue title, a refactor proposal, a hypothesis, a test name), use the term as defined in `GLOSSARY.md`. Don't drift to synonyms the glossary explicitly avoids.

If the concept you need isn't in the glossary yet, that's a signal: either you're inventing language the project doesn't use (reconsider) or there's a real gap (note it for `/domain-modeling`).

## Flag ADR conflicts

If your output contradicts an existing decision, surface it explicitly rather than silently overriding:

> _Contradicts "Exports are never pipeline inputs", but worth reopening because…_
