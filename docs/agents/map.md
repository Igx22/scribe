# Code map

What a directory listing does not show: the files that change together, and where
local data lives. For one module's scope, read the first line of its docstring:
`grep -m1 '"""' src/*.py src/judge/*.py`.

## Files that change together

### Model and effort options

- `src/scribe.py` `build_parser` declares every `scribe.sh` option and reads
  `SCRIBE_SUMMARIZE_MODEL` and `SCRIBE_REPORT_TABS`; `core.load_env` loads `.env`,
  and the environment wins.
- `openai_api.parse_model_spec` splits `MODEL[:EFFORT]`. The built-in defaults are the
  `DEFAULT_*` constants at the top of `reconciliation.py`, `summarization.py` and
  `judge/api.py`.
- `recording_pipeline.configure_mode` applies `--offline` and `--transcribe-only`;
  `recording_pipeline.judge_model` resolves `--judge-model`, then `SCRIBE_JUDGE_MODEL`,
  then the judge's default.
- `src/judge/cli.py` `parser` declares the `judge.sh` commands `research`, `revise`,
  `render` and `show`.
- Documented in README "Options" and "Configuration", and in USAGE "Command-line
  options" and "Payment and configuration". Where local permissions deny reading
  `.env.example`, take the variable list from README "Configuration".
- Tests: `tests/test_cli.py`, `tests/test_modes.py`.

### Debate judge report: layout and wording

- Wording: `src/judge/locales/{en,ru}.json`.
- One report section: `src/judge/sections/<name>/template.html` and `style.css`. The section `agreed`
  holds the agreements between the speakers; its tags in the scores, issue cards, claims and arguments come
  from macro `agreed_tags`, and the marks of what each position's grades take as given, at the head of the
  issue card's judge checks, from macro `rests`, both in `macros.html`.
- Shared layout: `src/judge/report.html`, `macros.html`, `base.css`, `responsive.css`.
- The data each section receives: `src/judge/render.py`. The transcript is
  `sections/transcript/`, included from `sections/sources/template.html`.
- The API usage block under the last section is `sections/usage/`, with its wording under
  `usage` in the locale files. `render.usage` builds its data from the runs in `report.json`
  and prices them with `report_usage.request_cost`, the function the summary footer uses.
- A prose field reaches the reader through the `rich` filter, which turns record and
  turn IDs into links. `render.referrers` reads every prose field, so a field shown
  without `rich` prints a raw `TURN` ID and leaves that turn's link back with nowhere
  to land.
- `src/judge/anchors.js` is the report's script for links: it opens folded groups, leads a
  link back from the transcript to the links that cite the turn, shows a
  quotation's link back to its claim, and shows the tip of a link to a record or a turn, of
  a transcript link back, and of an element that names its tip in `data-tip` (grey words,
  chess pieces) from `RECORD_TIPS`, which `render.record_tips` builds.
- The outline in the left margin is `sections/outline/`: `template.html` lists the
  title, the sections in the order of `nav` in the locale files, the issues and the `h3`
  sub-headings named in its `inner` map, from data the other sections already receive;
  `script.js`, the report's second script, marks the entry the reader is in and opens the
  panel on a tap. It has no section data of its own: `render.PARTS` adds its `style.css`.
  A new section or a new `h3[id]` needs its entry there; a test compares the outline with
  the page's headings.
- Tests: `tests/test_judge.py`. With Node.js installed it runs
  `tests/judge_anchors_check.cjs`, which follows a reader's clicks through a rendered
  report, the outline's included; extend it when `anchors.js`, the outline's script or a
  link's markup changes.

### Debate judge method

- `src/judge/prompts/algorithm.md` is the only document sent to the model, and its
  hash is part of the judge case key. `docs/specs/judge-framework-2.3.md` is the
  reference for people. Its file name carries the framework version; the links to it
  are in `docs/USAGE.md`, `docs/specs/ai-debate-judge.md` and the README text in
  `tests/judge_rubric_cases.py`.
  `algorithm-deprecated.md` is a historical record: leave it as it is.
  `docs/specs/research-objections.md` holds the reading and observations behind the
  rules on objections and denials; the rules themselves are in `algorithm.md` and the
  framework.
  `docs/specs/research-second-model-review.md` holds the reading and the proposal for
  a second model that reviews a judgment and its fact-check; none of it is implemented.
- The shape of a judgment: `src/judge/report.schema.json`, validated against the
  transcript in `src/judge/model.py`.
- Decisions: `docs/adr/0002-debate-judge-decisions.md`. Specification:
  `docs/specs/ai-debate-judge.md`.
- After a change to the method, run the live rubric cases, tiny Alice and Bob
  disputes with known answers:
  `./data/.venv/bin/python3 -I -B tests/judge_rubric_cases.py --run data/comparison/judge-rubric/<label>`.
  This sends one paid request per case, without web search. `--check DIR` re-checks
  judgments already saved there at no cost. `--only 03,23,29` (or a repeated
  `--only`) limits either mode to cases with those name prefixes; `--jobs N` judges
  up to N cases at once and prints each case's output as one block.
  To read a saved judgment, use `./judge.sh show --cache DIR` (grades, totals,
  turns, usage, `--compare DIR`) instead of parsing `report.json`. When a grade differs from the
  expectation, decide whether the method or the expectation is wrong before changing
  either.
- `docs/examples/judge-rubric/` is generated: one HTML report per rubric case and a
  `README.md` index, served as a site by GitHub Pages from `docs/` of `main`.
  Republish after the owner accepts a full run of a new method version, or once at
  the end of a series of report layout changes, with `--check DIR --publish`, where
  DIR is the latest full run listed by `ls -t data/comparison/judge-rubric`. It takes
  about 3 s, makes no API request and refuses `--only`, a case without a judgment,
  and judgments of another `algorithm.md`. The script is the folder's only editor.

### Debate judge inside the pipeline

- `recording_pipeline.load_judge`, `judge_model` and `publish_judgment`.
- Tests: `tests/test_judge_stage.py`.
- Documented in USAGE "Debate judge in the pipeline" and "Standalone debate judge".

### Launcher window

- `./scribe.sh` without arguments, or with `--ui`: `scribe.sh` `prepare_launcher` installs
  `requirements-launcher.txt` when `import webview` fails; `scribe.open_launcher` checks
  `--ui` and calls `launcher.run`.
- `src/launcher.py` holds the checks, the browser table, the `scribe.sh` command and the
  `Api` class the page calls; `src/launcher.html` is the page. Its `native_*` functions are
  the only ones that touch the system, each with a macOS and a Linux branch.
  `tests/__init__.py` replaces all of them before any test runs; `tests.LAUNCHER_NATIVES`
  keeps the real ones for tests that replace the system calls inside them.
- Report opening after `-f`, `--youtube` and `--tg-video`: `recording_pipeline.open_reports`, called from
  `scribe.main` and `recording_pipeline.process_download`, which both downloads share, and
  `launcher.native_open_reports`. `--monitor-dir` calls `process_files` directly and opens
  nothing.
- Notice of the first model download: `model_setup.missing_download_size` (the same file
  selection as `ensure_models`) → `launcher.models_notice` → `WindowState.notice` → `#notice`
  in the page, which shares the line under the form with `#error`.
- Telegram tab: `telegram_video.telegram_post` checks the link, `launcher.choice_error` shortens its
  message to the window's hint, `launcher.native_telegram_line` → `WindowState.telegram` → `#telegram`.
  `showProcessing` in the page switches off what **Download only** does not need. Approved
  layout: `docs/specs/telegram-launcher-tab.png`.
- Tests: `tests/test_launcher.py`; installation in `tests/test_setup.py`. Documented in
  USAGE "The launcher window" and README "Quick start" and "Options". Toolkit choice and
  Linux assumptions: `docs/adr/research-launcher-gui.md`.
- Preview of the page without pywebview: copy `src/launcher.html` to a scratch folder and,
  before its main `<script>`, define `window.pywebview = {api: {state: async () => STATE,
  choose_file: async () => null, run: async () => ({}), cancel: () => {}}}` with a
  `STATE` shaped like `launcher.WindowState`, its payment line included:
  `billing: {text: "Pays with API key · per request", warning: false}`. `?theme=dark` or
  `?theme=light` fixes the theme. Screenshot it as in "Report preview" with
  `--window-size=420,464`, the window's content area on macOS. The screenshot is taken before CSS transitions end, so a checkbox
  a script checks still looks clear: write `checked` into the copied markup instead.

### Telegram videos

- `src/telegram_video.py` holds the feature: `telegram_post` checks the link, `obtain` picks
  the way to get the video, `download_from_web` is the anonymous one,
  `download_with_saved_session` and `download_after_sign_in` use the TDL program,
  `download_only` is `--tg-video-download`.
  `scribe.download_telegram_video` checks its options. `--tg-video` is
  `recording_pipeline.process_telegram`; `scribe.main` checks its options beside those of
  `--youtube`.
- The lock, verification, publishing, record and reuse are shared with YouTube:
  `media_input.VideoSource`, `video_lock`, `downloaded_file`, `reuse_video`, `publish_video`.
- `scribe.sh` repeats the `--offline` check, before it prepares the environment, and installs
  nothing for an option that the Telegram option does not accept.
- TDL: `tdl_program` installs the pinned release (`TDL_VERSION`, `TDL_RELEASES`), `tdl` starts
  it with the session folder `SESSION` as its home, `follow` reads its output and `TdlLog` its
  log, `tdl_failure` sorts the errors. A new version of TDL can change all of this text; what
  is known about it: `docs/specs/research-telegram-tdl.md`. `signed_in` is a local check.
- Every use of TDL is inside `cleaned_up`, which stops it on Ctrl+C, SIGTERM and SIGHUP before
  Scribe ends, and `session_lock`. A sign-in happens only in `download_after_sign_in`, at most
  once per run. A run takes the lock of its post first, then that of the session; both are
  `media_input.waiting_lock`.
- Tests: `tests/test_telegram_video.py` runs the real yt-dlp extractor on made-up pages and
  replaces only its network access. `tests/test_telegram_session.py` starts
  `tests/tdl_stand_in.py` in place of TDL and signs in on a pseudo-terminal;
  `tests.isolate_telegram` keeps every other test away from TDL and the session. `scribe.sh`
  is tested in `tests/test_setup.py`. Documented in README "Options" and USAGE "Download one
  Telegram video". Specification: `docs/specs/telegram-video.md`.

### Billing and sign-in

- `src/billing.py` holds the feature: the sign-in (`sign_in`, `refresh`, `access_token`,
  `sign_out`), the credentials file (`CREDENTIALS`, `Credentials`), the question in `--setup`
  (`setup_dialogue`, `write_env_setting`) and what pays (`status`, `resolve`, `payer`,
  `console_line`, `launcher_line`). It imports only `core` and `openai_api`, so
  `DEFAULT_MODELS` repeats the stages' default models and a test compares them.
- `openai_api.Auth` carries the billing source, a function that returns the bearer for the
  next request, and for the plan a `renew` function for a bearer the server refused.
  `billing.plan_auth` builds the plan's `Auth` from `access_token` and `renew`;
  `billing.resolve` returns it in `recording_pipeline.process_files` and in `judge/cli.py`
  `respond`, and the text stages pass it on where they used to pass the key. `resolve` raises
  only `SignInExpired`, for a missing or unusable sign-in.
- After an HTTP 401, `openai_api.renews` asks `Auth.renew` once per request, in `api_request`
  and in `judge.api.call_once`; a second 401 gives `PLAN_SIGNIN`.
- GPT-Transcribe keeps the key: `recording_pipeline.compute_final` reads `billing.api_key`,
  and passes no key when `billing.choice` is `none`.
- `openai_api.http_request` builds the POST for the pipeline's `api_request` and for
  `judge.api.call_once`. `plan_body` adapts the body for the plan there and nowhere else, so
  cache keys and the judge's request hash are built from the unadapted request.
  `plan_error`, `PlanNotEligible`, `PLAN_RETRY_CODES`, `drops_output_limit` and `NO_BILLING`
  hold the plan's errors and messages; `read_stream` gives a plan response the shape of an
  API-key one.
- `--setup`: the `if args.setup:` branch of `scribe.main` calls `billing.setup_dialogue`
  before the media tools and the models, keeps a `core.AppError` from it and prints it with
  `billing.UNCHANGED` after the models are ready. `billing.choose_plan` signs out and saves
  nothing on `PlanNotEligible`.
- The sign-in accepts only its own `state`: `billing.same_state`, used by `CallbackHandler`
  for the listener and by `pasted_callback` for a pasted address.
- The `Billing:` line: `recording_pipeline.say_billing`, called from `process_files` and once
  from `recording_monitor.monitor_directory`, and `judge/cli.py` `main` for `research` and
  `revise`. The window's line: `launcher.native_billing_line` → `WindowState.billing` →
  `#billing` in `launcher.html`. Both come from `billing.payer`. On the ChatGPT plan `say_billing` and
  the judge's `main` print `billing.models_line` under it: the account's models, read with one
  request that waits at most `billing.MODELS_LINE_TIMEOUT` seconds.
- Usage: only a plan request carries `billing` in `core.TextUsage` and in
  `judge.api.Receipt`. `report_usage.summarize_usage`, `console_line` and `render_usage`, and
  the judge's `render.usage` with `sections/usage/template.html` and the `usage` wording in
  the locale files, price such a request with `report_usage.request_cost` into separate plan
  totals (`StageUsage.plan_cost`, `render.PlanUsage`) that never join the estimate, and mark it
  not charged. `tests/golden/api-key-usage.txt` holds API-key usage as rendered before plan
  pricing; `tests/test_plan_billing.py` compares it byte for byte.
- Redaction: `billing.remember_secrets` → `core.add_secret` → `core.redacted` for saved
  diagnostics, and `core.without_secrets` for the console's `ERROR:` lines in
  `recording_pipeline.process_files` and `recording_monitor.monitor_directory`, which
  replaces known secrets only and so leaves file names as they are.
  `console_log.credential_values` reads the tokens from the credentials file itself, because
  that script runs without Scribe's modules; `console_log.run` spells the file's path a
  second time.
- Tests: `tests/test_billing.py` (sign-in, credentials file, renewal, setup question),
  `tests/test_plan_billing.py` (requests on the plan, renewal after a 401, usage, the
  `Billing:` line, error lines), `tests/test_setup.py` (setup after a failed sign-in),
  `tests/test_launcher.py` (the window's line), `tests/test_console_log.py` (log redaction).
- Documented in README "Install" and "Configuration", and in USAGE "Prepare dependencies and
  models", "Payment and configuration", "The launcher window" and "Console logs". Decisions:
  ADR 0001 "The billing source stays out of cache keys and request hashes" and "A spent plan
  limit never falls back to the API key". Measurements, what was not measured and the sign-in
  sequence diagram: `docs/adr/research-chatgpt-plan-billing.md`.

### macOS Services launchers

- Finder Quick Action for one video: `macos-register-finder-hooks`, tests
  `tests/test_finder_hooks.py`, USAGE "Finder Quick Action (macOS)".
- Services item for a selected YouTube URL: `macos-register-youtube-service`, tests
  `tests/test_youtube_service.py`, USAGE "YouTube Services item (macOS)".
- Each script is self-contained: it registers its workflow in `~/Library/Services`
  and is also the program that workflow calls, which runs `scribe.sh --ui` with the
  file or the link. The tests source the script and replace its `native_*` functions,
  the only places that touch macOS.

### Diarization runtime per platform

- `core.platform_id` names the platform, `macos-arm64` or `linux-x86_64`, and `None` for an
  unsupported one; WSL2 is `linux-x86_64`. Platform checks read it rather than `platform`;
  `core.require_platform` refuses an unsupported platform, from `process_files` and
  `model_setup.ensure_models`; `recording_pipeline.check_platform_mode` refuses `mlx` and
  `all` off Apple Silicon, from `configure_mode` and `process_files`, except with
  `--summary-only`; `media_input.BUNDLED_FFMPEG` names each platform's
  bundled FFmpeg. The video folder for bare `-f` names and `--monitor-dir` is
  `recording_monitor.default_monitor_directory`, used by `scribe.collect_files`.
- `src/resources/models-manifest.json`: `diarization` describes the macOS runtime;
  `diarization.platforms.<platform>` holds another platform's runtime archive with its
  `runtime_version` and `runtime_sha256`. A runtime archive in `files[]` carries `platform`,
  and `model_setup.ensure_models` downloads only the current platform's.
- `core.model_manifest` moves the current platform's runtime into `diarization.runtime` and its
  two values into `diarization.identity`, so `model_setup.ensure_diarization_runtime` and
  `recognition` read one shape. Types: `core.ModelFile`, `core.PlatformRuntime`,
  `core.DiarizationModels`.
- The identity enters the diarization checkpoint keys through `recognition.diarization_spec`
  and `recording_pipeline`, and the timing keys through `stage_progress.timing_key`. Keep the
  macOS identity byte-identical, or existing macOS checkpoints are orphaned.
- `scribe.sh` checks the platform, finds Python and, on Linux, adds the CPU index of PyTorch
  to pip (`PIP_PLATFORM_OPTIONS`); `requirements.txt` limits `mlx` and `mlx-whisper` to macOS.
  On Linux `prepare_launcher` turns a failed window install during `--setup` into a warning,
  and a run that needs the window stops without a graphical session.
- Tests: `tests/test_platforms.py`. A test of the `mlx` or `all` mode carries the
  `tests.apple_silicon` decorator, so that it also passes on a Linux host.
- Decision: ADR 0001 "Linux x86_64 runs the same CPU pipeline". Documented in README
  "Requirements" and "Install", and in USAGE "Setup from GitHub" and "Windows 11 through WSL2".

### Summary report

- Template: `src/resources/summary.html`. Rendering and header metadata:
  `src/report_html.py`. API usage footer: `src/report_usage.py` with
  `src/resources/api-pricing.json`. `report_usage.request_cost` prices one request for
  this footer and for the judge report's usage block. `report_usage.console_line` is the
  one-line total that `recording_pipeline.process_file` prints when a recording ends.
- Tests: `tests/test_summary_html.py`, which runs `tests/report_theme_check.cjs` when
  Node.js is installed, and `tests/test_report_*.py`.

### Static types

- `ty.toml` and `ruff.toml` configure the checks; `requirements-dev.txt` pins the
  tools and the stub packages.
- A persisted JSON shape is a `TypedDict` in the module that writes it. `core`:
  the artifact envelope `Artifact` and `ArtifactRef`, the cache `Manifest`, the
  `.summary.err` `DiagnosticsDocument`, and `ModelManifest` for
  `src/resources/models-manifest.json`. `stage_progress.TimingDocument`:
  `data/.cache/timings.json`. `media_input.VideoRecord`: `<hex video ID>.json` in the
  `VideoSource.state_folder` of the output folder; `YouTubeMetadata` extends it for
  `.scribe-youtube`; `.scribe-telegram` holds the plain record.
  `recognition`: the word, voice and GPT chunk payloads and the speaker-assigned `Turn`.
  `reconciliation`: the plan part, its cache key and payload, and `Supplement`.
  `summarization.SummaryBatch`: `summary.combined`. `youtube_comments`: the comment
  snapshot, filter batches, themes and digests. `report_html`: the `summary.header`
  artifact and the two header metadata shapes.
  `recording_pipeline`: the final transcript (`FinalTranscript`), the output state
  `outputs/<id>/state.json` (`OutputState`), the request selection and `SourceReport`.
  `report_usage.Pricing`: `src/resources/api-pricing.json`. `openai_api.Request` and
  `Response`: the Responses API body and result that stages save in `responses`.
- The judge's `report.json` is `judge.model.JudgeReport`; its `analysis` mirrors
  `src/judge/report.schema.json`, and a test in `tests/test_judge.py` keeps the two
  aligned. `judge.cli.Options` types the judge's parsed options.
- `scribe.Options` types the parsed `scribe.sh` options; other modules import
  `scribe` under `TYPE_CHECKING` to annotate `args`.
- `tests/test_console_log.py` keeps `src/console_log.py` valid for the Python 3.9
  that `scribe.sh` may start it with.

### Pipeline prompts

- Each prompt is a `*_PROMPT` constant in its feature module (`reconciliation.py`,
  `summarization.py`, `report_html.py`, `youtube_comments.py`).
- The reconciliation and summary prompts are hashed into their stage's cache key:
  editing one makes the next run pay for that stage again.

## Local data

Everything under `data/` and `.local/` is ignored by git and belongs to the user:
read it, add experiments under `data/comparison/`, and keep every existing file.
Deleting or tidying waits for the user's instruction about that item. Rebuilding
derived files is fine: `./judge.sh render` on a cache case rewrites that case's
`report.html` and `sections/` from its `report.json`.

- `data/.venv/`, `data/models/`: the Python environment and model weights.
- `data/tdl/`: the TDL program, downloaded on first use.
- `data/.cache/<recording sha256>/`: checkpoints for one recording.
  `outputs/<id>/state.json` records the published pair; `judge/<id>/` is one judge
  case with `report.json`, `report.html` and `sections/`.
- `data/log/`: console logs, one per run.
- `data/comparison/<experiment>/`: experiment outputs, kept apart from ordinary results.
- `data/*.log.md`, `*.summary.html`, `*.judge.html`: results of runs started from the
  repository root.
- `.local/testrecords/`: recordings and transcripts for live runs, when present.
  `alice-bob-2x2.log.md` and `conflict-1.log.md` are tiny synthetic transcripts for
  a cheap judge run.
- `.local/judge*/`: superseded drafts of the judging method. The current method is
  in `src/judge/prompts/`.
- `~/.config/scribe/chatgpt.json`, outside the repository: the user's ChatGPT sign-in with
  its tokens, and `chatgpt.json.lock` beside it. Never print, copy or edit it: the refresh
  token is single-use.
- `~/.config/scribe/telegram/`, outside the repository: the user's Telegram session, and the
  empty `telegram.lock` beside it. Never read, copy or run anything against it, nor against
  the user's own `~/.tdl`.

## Report preview

Check a rendered report yourself before showing it:

1. Judge report: rebuild it without an API request with
   `./judge.sh render --cache data/.cache/<recording sha256>/judge/<id> --html <report>`.
   The case of an existing report is the one whose `report.json` holds the sha256 in
   that report's `<meta name="judge-transcript">`.
2. Take a headless screenshot into a scratch directory outside `data/`, then read
   the PNG:
   `/Applications/Firefox.app/Contents/MacOS/firefox --headless --no-remote --profile <scratch>/profile --window-size=1300,1250 --screenshot <scratch>/shot.png "file://<absolute path>.html"`.
   The screenshot covers one window height. To see one section, screenshot a scratch
   copy with injected CSS that hides the others, for example
   `main>section:not(#scores){display:none}`. For a README gallery image at double
   density, inject `html{zoom:2}` into the scratch copy and double the window size:
   the headless screenshot ignores `layout.css.devPixelsPerPx`. Crop the scrollbar
   strip at the right edge. The gallery files are `docs/examples/<name>.png` and an
   800 px wide `<name>-preview.webp`.
   `docs/examples/judge-russell-copleston.html` is not a plain copy of its cache case:
   voice `A` is shown as "Father Copleston". It was rendered from the case's
   `report.json` after replacing that label in `analysis.speakers`, in the verdict lead,
   in one limitation note and in the transcript's turn headers, adding
   `A = Father Copleston, ` before `B = Lord Russell` in the transcript's speaker names
   line, with the transcript hash recomputed. `judge.sh render` on the case writes the report with `A` again.
3. Links, folded groups and hover show in no screenshot. Check them along the
   reader's path: start from the page, click the link, then click the link back. A
   URL fragment typed by hand skips the click and proves nothing about it. Serve the
   scratch directory with `python3 -m http.server <port> --directory <scratch>` and
   drive `http://localhost:<port>/<report>.html` in the Browser pane, which opens no
   `file://` path outside the session's folders. After re-rendering, add `?v=<n>`
   to the URL: the pane keeps the earlier copy.
4. Show the user with `open -a Firefox "<absolute path>.html"`; a `#section`
   fragment on a `file://` URL lands on that section.

During a series of layout tweaks, keep each round light: run the judge tests alone
(`./data/.venv/bin/python3 -I -B -m unittest discover -s tests -t . -p 'test_judge.py'`,
about 4 s) and show the change on the one report the user is looking at. Run the full
suite and republish the rubric examples once, when the series ends.

## Verifying on a remote Linux machine

Linux checks run over SSH on a machine the owner provides. Its address, user and key names
stay out of the repository and the issues; the owner creates `.env` there.

- Keep everything under one remote directory, `~/scribe-test/`: a bare repository, the
  working copy, scratch downloads, test recordings and logs. Scribe's environment, models and
  caches live in `data/` of the working copy, so `du -sh ~/scribe-test` measures the
  footprint, and cleaning up is removing that directory once the owner agrees.
- Send code with `git push`, not by copying files, and push nothing to GitHub for the test:

  ```bash
  ssh <host> 'git init --bare ~/scribe-test/scribe.git && git clone ~/scribe-test/scribe.git ~/scribe-test/scribe'
  git push <host>:scribe-test/scribe.git HEAD:refs/heads/linux-test
  ssh <host> 'cd ~/scribe-test/scribe && git fetch && git checkout --detach origin/linux-test'
  ```

- Start long commands detached, so that a dropped connection does not stop them, and read
  the log with short SSH commands:

  ```bash
  ssh <host> "tmux new -d -s setup 'cd ~/scribe-test/scribe && ./scribe.sh --setup > ~/scribe-test/setup.log 2>&1'"
  ssh <host> 'tail -n 20 ~/scribe-test/setup.log'
  ```

- A non-interactive SSH session may leave `~/.local/bin` out of `PATH`; prefix
  `PATH="$HOME/.local/bin:$PATH"` when Python comes from uv.
- Copy test recordings into `~/scribe-test/records/`. Their content, participants and
  transcript excerpts never go into the repository or an issue.
- A clean-install check runs in a fresh `ubuntu:24.04` container with its own `data/` under
  `~/scribe-test/`. Remove only that container and image, by name; never prune Docker on a
  machine other projects use.
