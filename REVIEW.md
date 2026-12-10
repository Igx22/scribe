# Review instructions

## Important means

- Weakened anchor/speech validation, erased uncertain speech, guessed speaker names.
- An export (`.log.md`, report) read as pipeline input.
- Completed pair replaced without `--force`, missing backup, symlink output overwritten.
- Cache key missing model, settings or an upstream input.
- API call, download or upload reachable under `--offline`; audio uploaded by a local mode.
- Credentials or transcript text leaking into console logs, `.summary.err` or issues.
- Recording or comment text able to act as prompt instructions.

Style, naming and refactoring are Nit at most. Report at most five Nits.

## Always check

- Changed mode boundary, output protection or resume behavior has a test and a README/USAGE update.
- A new dependency or packaging step is justified by the task.
- `ruff check` and `ty check` report no errors; a new `# ty: ignore[rule]` names its rule and reason.
- No personal paths, recordings or generated results in committed files.

## Do not report

- `docs/examples/` and hashes in `src/resources/models-manifest.json`.
