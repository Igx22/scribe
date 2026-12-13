# AI Debate Judge

Implemented specification for the Scribe debate judge. The standalone judge is tracked in [#12](https://github.com/Igx22/scribe/issues/12), its [stage in the recording pipeline](#scribe-pipeline-stage) in [#14](https://github.com/Igx22/scribe/issues/14).

## Problem Statement

A reader wanted to follow a debate verdict back to the arguments, exact words and evidence behind it. An early report had the desired layout, but asking a model to produce another HTML document let it choose different sections, columns and styles each time. A change to the wording of a verdict could also trigger another investigation into facts already checked.

The report needs to preserve two things independently. The saved judgment records what was found and why. The report design fixes where a reader will find it on every subsequent build.

## Solution

The judge accepts a speaker-labelled Scribe transcript or an excerpt of complete turns. One research request returns the analysis for the whole conversation. Python validates it, saves a case in a cache directory and produces one standalone HTML report in English or Russian. The owner can then choose among three commands. Each takes the case's `--cache` directory.

| Command | What it reads | What it does | Model submissions |
| --- | --- | --- | --- |
| `research` | `--log` transcript, report language and assessment date | Investigates the dispute, checks material claims and writes a case to `--cache`. Hosted web search is enabled by default. | One for a fresh investigation |
| `revise` | The case in `--cache`, `--edit` selections and a plain-language `--instructions` | Reconsiders selected wording or judgments against saved evidence. Replaces the judgment in that cache and keeps the one it replaced. | One for a new revision, with web search disabled |
| `render` | The case in `--cache` | Rebuilds the section files and HTML locally. | Zero |

Each command rebuilds `report.html` inside the cache. `--html FILE` also writes the same report to a chosen file.

### Command examples

`./judge.sh` runs the judge in the project's Python environment and installs Jinja2 and jsonschema on its first run. Paths are relative to the caller's directory. A fresh model request reads `OPENAI_API_KEY` from the environment or the project's `.env`. The first command assumes a transcript named `talk.log.md`. The next two use the case it creates.

```sh
./judge.sh research --log talk.log.md --cache data/judgments/talk --html data/judgments/review.html

./judge.sh revise --cache data/judgments/talk \
  --edit verdict.lead --instructions "Summarize the existing ruling in two sentences."

./judge.sh render --cache data/judgments/talk --html data/judgments/review.html
```

To reset the investigation, run `research` with a fresh cache directory. To rewrite an explanation, use `revise`. To reconsider one score, select a field such as `--edit POS3.scores.LOG` and explain the suspected error in `--instructions`. After changing a template or CSS, use `render`. Repeating the research command or the latest revision on its cache reuses the saved result with zero submissions.

The default model is `gpt-6.3-astra` with `max` effort for research and revision. Both accept `--max-output-tokens` and `--model MODEL[:EFFORT]`, the form Scribe uses for `--summarize-model`. `SCRIBE_JUDGE_MODEL` in the environment or the project's `.env` supplies one selection for both commands, and `--model` overrides it. Research accepts `--no-search` for a transcript-and-derivations assessment. `--assessed-on YYYY-MM-DD` sets the evidence cutoff. The default is the local date on first research. Revision retains that cutoff and the case's language.

The report language is English or Russian. Research detects it from the transcript as the language whose script, Latin or Cyrillic, holds at least 51% of the letters spoken in the turns. `--language en` or `--language ru` overrides detection. When neither script reaches 51% and no language is given, research stops before calling the API. The detected and the explicit language produce the same request. Setup and all options are in the [usage guide](../USAGE.md#standalone-debate-judge).

### How one answer becomes fourteen files

<a id="d001"></a>

**D001. From one judgment to fourteen section files and one HTML report**

```plantuml
@startuml
!pragma layout smetana
skinparam shadowing false
skinparam defaultFontColor #172B36
rectangle "OpenAI Responses API\nOne complete analysis" as api #FFFFFF
package "Local AI Debate Judge" {
  component "Accept and validate\nthe judgment" as accept #DBEAFE
  artifact "report.json" as master #DBEAFE
  component "Build 14 section views\nin memory" as views #DBEAFE
  artifact "sections/*.json" as files #DBEAFE
  component "Render HTML" as render #DBEAFE
  artifact "Section templates\nand CSS" as templates #DBEAFE
  artifact "report.html" as page #DBEAFE
}
api -right-> accept
accept -down-> master
master -down-> views
views -down-> files
views -right-> render
templates .down.> render
render -down-> page
legend bottom
  Blue = judge component or file. White = existing service.
  Solid arrow = data flow. Dotted arrow = fixed layout input.
endlegend
@enduml
```

The model's answer becomes the `analysis` field inside `report.json`. Python adds the transcript, methodology, dates and run history around it. A section file is a view prepared for a particular part of the page. For example, an issue card needs a speaker's position, its arguments, the claims in each argument and the speaker's scores. Python joins those records by ID for `questions.json`. It uses the same scores and the issue weights to calculate `scores.json`.

The renderer uses those views in memory to write both the fourteen small JSON files and the HTML. It looks up turn anchors and the methodology version in the validated case. Only `report.json` is needed to regenerate the outputs with the installed renderer. Durable content edits belong in that master or in a new revision. The next render overwrites edits made directly to a generated section or the case HTML.

## User Stories

1. As a report owner, I want to assess an existing transcript so that I can use the judge independently of recording and transcription.
2. As a report owner, I want to submit the entire debate once so that the judge can follow corrections and concessions across distant turns.
3. As a reader, I want a verdict on each substantive question so that I can see where the participants disagree, agree or lack enough evidence.
4. As a reader, I want separate grades for correctness, evidence presented and logic so that I can distinguish what a speaker showed from what the judge verified later.
5. As a reader, I want quotations linked to the original speaker and timestamp so that I can check an interpretation in context.
6. As a reader, I want uncertainty about a voice, word or missing passage to remain visible so that I can judge how much the transcript supports.
7. As a reviewer, I want sources, calculations and shared evidence identified so that I can reproduce a finding and recognize repeated support.
8. As a reader, I want the shared comparison set and its denominator so that I can tell what portion of the debate a total covers.
9. As a report owner, I want to revise one conclusion against saved facts so that an editorial correction costs one bounded revision request.
10. As a report owner, I want to reopen a case after interruption so that a completed model response can finish validation and publication locally.
11. As a maintainer, I want a fixed template for each section and issue card so that reports retain the approved layout as the amount of evidence changes.
12. As a reader, I want a self-contained report whose links open the cited passages on a phone or desktop so that I can inspect it away from the generating machine.
13. As a report owner, I want a revision to keep the judgment it replaces so that the case has one address and an earlier ruling stays recoverable.

## Implementation Decisions

### Judging framework

| Document | Role |
| --- | --- |
| [Framework overview](judge-framework-2.3.md) | Introduces the framework for human readers and explains why the judge uses these methods to check evidence, assess arguments and assign scores. |
| [Rubric cases](../../tests/judge_rubric_cases.py) | Short disputes with known answers and the grades expected for them. A maintainer runs them against the live judge after changing the method; one complete run is published as [judged examples](../examples/judge-rubric/). |
| [Sources for new rubric cases](research-debate-datasets.md) | Short two-person debates with transcripts, votes or commentary, and examples of what each source can help test. |
| [Operational algorithm](../../src/judge/prompts/algorithm.md) | The current judging instructions. This is the only Markdown document that `research` and `revise` send to the model. It defines the procedure, the CORR/EVID/LOG rubric and the required JSON response. |
| [Deprecated judging prompt](../../src/judge/prompts/algorithm-deprecated.md) | Earlier version of the instructions, from when the model generated the HTML report directly. Kept for historical reference. |
| [Agreements between the speakers](judge-agreements.md) | The specification behind the agreement records, the "Agreed" section and the rule that nobody is graded on what the speakers share. |
| [Research note on objections](research-objections.md) | Reading and observations behind the rules on objections and denials. It is not sent to the model. |
| [Research note on a second-model review](research-second-model-review.md) | Reading and a proposal for a second model that reviews a judgment and its fact-check. Nothing in it is implemented. |

### What the model receives and returns

The CLI loads `prompts/algorithm.md` for both modes and sends the strict JSON Schema separately. Report layout, CSS, localized labels and section files stay on the rendering side.

| Mode | Contents of the request | Accepted result |
| --- | --- | --- |
| `research` | Mode, language, cutoff, search availability, transcript filename and header, and all turns with their IDs, speakers, times and original text. | One complete analysis object. Hosted search can perform several actions inside the same submission. The judge records the returned model, effort, usage, response ID, search count and URLs. |
| `revise` | Mode, language, original cutoff, full prior analysis, cited turns, requested change and the resolved list of editable fields. | One complete candidate analysis. Python validates its shape, checks record IDs and ordering, then copies only permitted values into the prior analysis. An earlier methodology snapshot stays local. |

Revision reuses the evidence gathered during research. Even a one-field edit still sends the prior analysis and generates a full candidate, so its token use and latency depend on report size. Offline rendering removes the model call entirely. Publication requires a complete JSON answer. Reaching the output limit before that point leaves the destination unpublished.

<a id="d002"></a>

**D002. A fresh research or revision request**

```plantuml
@startuml
hide footbox
skinparam shadowing false
skinparam defaultFontColor #172B36
participant "Judge CLI" as cli
participant "OpenAI Responses API" as api
participant "Hosted web search" as web
alt research
  cli -> api : Algorithm, schema and all transcript turns
  opt Search enabled and used
    api -> web : Check external evidence
    web --> api : Search results
  end
else revise
  cli -> api : Algorithm, schema, prior analysis, cited turns,\nedit instruction and allowed fields
end
api --> cli : One complete analysis JSON and receipt
group#DBEAFE #EFF6FF Local acceptance
  cli -> cli : Save the response checkpoint
  opt revise
    cli -> cli : Copy allowed values into the prior analysis
  end
  cli -> cli : Validate and render the case
  opt revise
    cli -> cli : Keep the replaced master in revisions/
  end
  cli -> cli : Write report.json, then its views
end
@enduml
```

### Case data and evidence

The analysis has fourteen top-level fields. `header`, `verdict`, `score_notes`, `source_note` and `limits` hold the report text and its qualifications. The other nine are record collections. Their stable IDs link text, tables and citations within a case.

| Collection | ID example | What it owns |
| --- | --- | --- |
| `speakers` | `SPK1` | An attributable participant and their exact transcript label. |
| `issues` | `ISSUE1` | A neutral question, weight and reason, scope, passages, judge's checks, ruling and what would resolve it. |
| `positions` | `POS1`, `POS1-VER2` | One speaker's answer on one issue, its own turn anchors, clarity, history, three issue-level grades and the agreements those grades take as given. A version preserves an earlier or revised formulation. |
| `claims` | `CLAIM1` | A checkable statement, position or version, verbatim excerpt, turn, verification status, evidence references, role and limits. |
| `arguments` | `ARG1` | Grounds and conclusion, linked claims, premise check, local EVID/LOG grades, dependency groups and reply. |
| `groups` | `GRP1` | The common origin of arguments or evidence that appear more than once. |
| `agreements` | `AGR1` | A fact, an argument or an answer to an issue that the speakers explicitly share: its kind, issue, the claims or argument it was formed from, the speakers who share it, the agreed wording, its form (`mutual`, `accepted` or `refined`), the turns where it was stated and accepted, and the judge's verification status, evidence and finding. |
| `sources` | `SRC1` | Transcript, web source or settled common knowledge, date and scope, finding and limitations. A web record carries the consulted URL. A general-knowledge record has none, and the report labels it as a fact no source was consulted for. |
| `derivations` | `DERIV1` | A reproducible calculation, proof or counterexample, with inputs, steps and scope. |

Python assigns `TURN1`, `TURN2` and subsequent IDs in input order, including overlaps and unresolved speech. An excerpt retains the recording timestamps and gets turn numbers local to the excerpt. An explicit `Excerpt:` header makes the report label the selected turn count and full recording duration separately. The saved transcript preserves the original uncertainty markers.

The algorithm treats the transcript and retrieved pages as evidence. It distinguishes asserted positions from questions, quotations of others, hypotheticals and corrections. A position anchor must belong to the recorded speaker. A claim quotation must match a contiguous passage in that speaker's turn after whitespace and recognition-wrapper normalization. The checker validates record IDs, references and score ranges. For research, each registered web URL is also compared, by host and path, with the returned search trace. A source absent from the trace is listed in a console warning, marked in red in its cell of the source table, and the report is published as returned: the trace is a provenance signal, not a gate. Assessing what the publication actually supports remains part of judging.

The ledger records `supported`, `supported_with_correction`, `refuted`, `conflicting_evidence`, `insufficient_evidence`, `not_verifiable_as_stated` or `not_checked` for each claim, and the same statuses for each agreed wording. The page displays a localized label alongside the machine-readable status. The report preserves unresolved and unchecked claims alongside established findings.

The version 2 master stores `schema_version`, `assessed_on`, `transcript`, `algorithm`, `analysis` and `runs`. Text snapshots include their names, contents and SHA-256 digests. Each API run carries a request fingerprint and receipt. A revision appends its instruction, allowed fields and the digest of the master it replaced to the run history. When the operational method changes, `research_method` retains the initial research method. Version 1 cases with the historical `framework` snapshot can still be rendered or used as a revision's parent.

### How scores are decided and calculated

The judging procedure reconstructs what was said, groups the dispute into neutral questions, and fixes each issue's weight from 1 to 3 according to its role in the discussion before external checking. It then traces position versions, arguments and decisive claims, checks supporting and contrary evidence, assigns grades, interprets comparable issues and audits the verdict. The final adopted position supplies the issue-level grade. Earlier versions and individual arguments remain available for diagnosis.

The judge grades the disagreement. An agreement is a fact, an argument or an answer that the speakers explicitly share; silence, a change of topic or an acceptance for the sake of argument is not one. The model records each agreement and checks its wording like a claim, and nobody is graded on it. Every position on an agreed issue has `null` on all three criteria, and an agreed argument has `null` local grades. On an issue that stays disputed, an agreed fact or argument is taken as given on all three criteria for the positions of the speakers who share it, even when the judge refuted it; each such position lists it in `agreement_refs`, and the report marks the grades that rest on it. The model decides all of this. Python only rejects an inconsistent answer: an agreement with an unknown record or turn, fewer than two speakers, a listed speaker without a turn among its turns, or a checked status without evidence; a grade on an agreed issue or a local grade on an agreed argument; or a position that rests on an agreement its speaker does not share. A case saved before agreements were recorded loads as one that records none.

| Axis | Question answered |
| --- | --- |
| `CORR` | How well does the position hold up against the available evidence or a valid derivation? A source found by the judge can affect this grade. |
| `EVID` | How strong were the grounds the speaker actually presented or explicitly adopted? |
| `LOG` | How well do those grounds support the conclusion and its stated certainty? |

Each position grade has an integer value from 0 to 4 or `null`, qualitative confidence and a rationale. Zero is a substantive grade. A dash represents an unresolved or inapplicable grade. Clarity is described in words. An argument's local grades explain its contribution to the issue. They add no separate weight.

Python calculates a separate comparison set for each axis. It includes an issue when the issue is not agreed, at least two speakers are being compared and every compared speaker has a position with a numeric grade on that axis. An agreed issue is also outside the budget that coverage is measured against; when every issue is agreed, every total and the coverage are dashes. Each speaker earns the sum of *issue weight × grade* over that set. The maximum is *4 × sum of included weights*. The report shows the included IDs, issue count and weight coverage. An empty set displays a dash. The three axes have separate totals.

For example, if Alice and Bob both have a LOG grade on one issue of weight 2, Alice's grade of 4 contributes 8 out of 8 possible points. If Bob's LOG is `null`, that issue drops out of the shared LOG comparison for both. Alice's individual 4 remains visible on the issue card.

<a id="d003"></a>

**D003. How the judge compares speakers on one axis**

```plantuml
@startuml
skinparam shadowing false
skinparam defaultFontColor #172B36
skinparam activityBackgroundColor #DBEAFE
start
:Choose one axis (CORR, EVID or LOG);
:Leave out the agreed issues;
:Select issues with at least two speakers\nand a numeric grade for every speaker;
note right
  Zero counts. A missing position
  or null grade excludes the issue.
end note
if (Any eligible issues?) then (yes)
  :For each speaker, sum\nissue weight × grade;
  :Show points out of\n4 × sum of eligible weights;
else (no)
  :Show a dash for each speaker;
endif
:Show which issues counted, their number\nand their share of the disputed weight;
stop
legend bottom
  Blue = calculation performed by the local judge.
endlegend
@enduml
```

### Revision boundaries

`--edit` accepts a section, an editable field or a stable record ID with its field. It can be repeated. For example, `POS3.scores.LOG` means the LOG grade object on the record with ID `POS3` in the positions collection. The instruction can ask the judge to reconsider the value, confidence or rationale. A justified reconsideration can keep the numerical value.

| Selection | Fields it opens |
| --- | --- |
| `heading`, `verdict`, `scores`, `limits` | Report title, verdict prose, score interpretations and coverage, or limitation notes and selected resolution issues, respectively. A field such as `verdict.lead` narrows the edit further. |
| `questions` or an issue ID | Ruling, its references and what would resolve the question. |
| `claims`, `arguments` or a record in either | A claim's role and limitation, or an argument's premise check and reply. |
| `sources`, `derivations` | Source commentary and limitations, or derivation titles and limitations. `source_note` selects just the introductory commentary. |
| `resolution` | The selected issue IDs and the tests that would resolve issues. |
| `agreed` or an agreement ID | The judge's finding on an agreement. |
| A position's `scores.CORR`, `scores.EVID` or `scores.LOG` | That position's grade on the selected axis and the dependent interpretations described below. A position on an agreed issue has no grade to select. |

A score edit also opens its issue ruling and references, that axis's interpretation, coverage text, limitation notes and the verdict's lead, highlights and comparison. Editing an issue ruling or its references opens those three verdict fields. Python recalculates totals from the accepted grades. The remaining values come from the parent case. Quotations, speaker assignments, claim verification statuses, source findings, derivation steps, record identities and issue weights are protected, and so are an agreement's kind, wording, speakers, turns and status and every position's `agreement_refs`. Fresh evidence, a new fact-check or deciding again whether something was agreed requires a new `research` case.

A revision replaces `report.json` in the cache. The master it replaced is first saved under `revisions/` as `NNNN-<digest>.json`, where `NNNN` is the number of runs in that master and the digest identifies its content. The request for a revision embeds the judgment being revised. The kept master therefore lets a repeated command be recognized as the one that produced the current judgment. Copying a kept master over `report.json` returns the case to that judgment. A revision made from there starts another branch and leaves the kept files in place.

### Report sections in reading order

The approved local report `judge-report1-good2.html` supplied the visual reference. There are fourteen section views and eight main navigation targets. The shell places the heading before those targets and the usage block and footer after them. Sources contains Derivations and Transcript. Limitations contains Resolution. Each view has its own JSON, Jinja HTML template and stylesheet. Shared CSS defines type, spacing and tables. Section rules and responsive and print rules complete the design. The templates escape model-authored text and resolve record IDs to links. The exported HTML embeds the styles and the link-handling script.

| View | Data and fixed contents |
| --- | --- |
| `heading` | Title, conversation date and duration, assessment date, method version and navigation. An excerpt also shows the selected turn count. |
| `verdict` | Lead ruling, linked findings, comparison with a link to the score tables, and the date or evidence-cutoff note. |
| `scores` | Titled "Scores". Two tables; the report calls an axis a criterion. "Total points" comes first, followed by the participants line, which holds the targets of the report's speaker links, and a paragraph on how the totals are counted. Its columns are criterion, points per participant, issues counted, the maximum and interpretation; CORR points are plain, EVID and LOG points smaller and gray after their icons. Each CORR total carries a chess piece by its share of the leader's points: king for the leader (and ties), then queen from 90%, rook from 70%, bishop from 50%, knight from 25% and pawn below; a legend under the totals explains them. "Grades by issue" follows: issue ID, one column per participant, which lists the grades one per line in the same style, CORR on top, then full question, weight in the dispute written as a multiplier (× 3) and reason; a note on reading the grade cells follows the table. The row of an agreed issue shows an "agreed" tag that links to its agreement in place of grades, and the note says how many issues are agreed and outside the totals. A grade that takes an agreement as given carries a "given" mark that links to it; an agreement the judge's check did not confirm is marked in orange with an exclamation mark. Expandable details show the arithmetic with coverage of the disputed issues and their weight, and the rubric. |
| `agreed` | Titled "Agreed between the speakers", after the scores and before the issue analysis. Three tables, for agreed facts, arguments and issues, each with the agreement, its issue and source records, the agreed wording or shared answer, who agreed and where, the localized and machine-readable status, the judge's finding with its evidence, and the effect on grades. A table without rows is left out; a report without agreements shows one line that says so. |
| `questions` | One issue card per neutral question. Python joins the positions, arguments and claims. The card order is specified below. |
| `claims` | The six columns show claim/issue, participant/version/time, statement and excerpt, verification status, verification basis, then role and limits. A claim an agreed fact was formed from shows an "agreed" tag beside its own status. |
| `arguments` | The seven columns show argument/issue, participant/version, grounds and conclusion, premise check, local EVID/LOG, shared provenance, then objection and reply. An agreed argument shows an "agreed" tag in place of its local grades. A disclosure lists the dependency groups. |
| `sources` | A source note introduces the table. Its six columns show ID, source, date and scope, checked passage or result, linked claims and agreements, then limits and provenance. Python derives the reverse links from the evidence references of each claim and then each agreement. |
| `derivations` | The five columns show ID, question checked, inputs and steps, linked claims and agreements, then scope. |
| `transcript` | Every supplied turn, in source order within ten-minute groups, with a separate group for unresolved time. A cited turn is marked, a turn inside a passage written as its first and last turn is marked more faintly, and the words a claim quotes are underlined. A passage that spans the whole transcript marks nothing. Following a link opens the enclosing disclosure and highlights the claim's quoted words, or the whole turn for a reference without a quotation. Turn numbers are not displayed. Pointing at a cited turn shows links back to the agreements, issues, positions (their statement, version or score reasons), claims and other records or sections that refer to it, and pointing at quoted words shows a link back to their claim. The original speaker and uncertainty markers are visible. |
| `limits` | Coverage, gaps, ambiguities and open questions that affect interpretation. |
| `resolution` | Selected central issues paired with their recorded `would_resolve` tests. |
| `usage` | The API usage of the judgment's own saved runs, under the last navigation target: one line with the requests, tokens, web searches and estimated cost, and a folded table with one row per request. Python prices the runs with the installed price list when it renders. |
| `footer` | Name and version of the methodology and a link back to the score tables. |

Every issue card follows the same sequence by design.

1. Issue ID and full question; for an agreed issue, one line with the "agreed" tag and the shared answer, so the reader knows at once why the card has no grades; then scope and linked transcript passages.
2. One slot per participant with position, turn references, clarity, the agreements its grades take as given, arguments and their claims. A missing attributable position gets an explicit message and a score row with dashes.
3. Judge's checks, each with the basis for the check and the finding.
4. A four-column scorecard with participant/position, CORR, EVID and LOG.
5. For an agreed issue, the judge's check of the shared answer: its "agreed" tag and status on one line, then the finding; then the issue ruling and its references.
6. Expandable reasons, confidence and limitations for each assessed position, position history where available, and what evidence could change the assessment.

The number of issues, rows and findings follows the evidence. Templates fix the order, column roles, disclosures and anchor behavior. Fresh research may reach a different judgment. Rendering the same case with the same renderer, labels and styles produces identical output bytes.

### Reuse, recovery and output protection

| Situation | Behavior |
| --- | --- |
| Same research request and source, cache with a case | Compare the request fingerprint of the first run, the transcript snapshot and the research method. Rebuild from the saved master with zero model submissions. Later revisions stay in place. |
| Same revision command as the latest run | Rebuild the request from the kept master that the latest run replaced and compare fingerprints. A match rebuilds from the saved master with zero model submissions. Without the kept master the command is a new revision. |
| Different research request or source, cache with a case | Stop before calling the API. The fingerprint includes the model, effort, output limit, search setting, method, schema and request data. A fresh directory starts a new investigation even when another directory holds a case for that transcript. |
| Directory without a case | `research` accepts a new directory or one that holds only its own checkpoint and lock. It refuses any other existing directory. `revise` and `render` stop and leave the directory as it is. |
| Complete JSON answer, local validation or rendering interrupted | Save the answer and receipt in `.response.json` inside the cache before validation and publication. An identical retry replays it, including the original date if the retry crosses midnight. Until then a different online command on that cache stops before calling the API. A persistently invalid answer is discarded by deleting the checkpoint or by a fresh investigation in another directory. |
| Successful publication | A lock inside the cache serializes its commands. Render every output in memory first. A revision then saves the master it replaces. Writing the new `report.json` is the commit point. The section files and HTML follow and the checkpoint is removed. |
| Interruption after the commit point | The master is current and some views are stale. Repeating the command or `render` rebuilds them offline. |
| Rebuild or named HTML export | Rendering works from the master with the recording, original transcript file and API key absent. An existing HTML target must identify the same transcript, and an online command checks this before calling the API. Use a distinct export name to keep two versions of the same transcript side by side. |

<a id="d004"></a>

**D004. Saved case states and the cost of a retry**

```plantuml
@startuml
!pragma layout smetana
hide empty description
skinparam shadowing false
skinparam defaultFontColor #172B36
state "No completed response" as fresh #DBEAFE
state "Response checkpoint" as pending #DBEAFE
state "Published case" as published #DBEAFE
[*] -down-> fresh
fresh -down-> pending : submit once and save\nthe complete JSON and receipt
pending -down-> published : validate, render, then replace\nreport.json and its views
published -up-> pending : new revision: submit once\nthe master stays until it is replaced
pending -right-> pending : local validation or publication fails\nmatching retry reuses the response
published -right-> published : render, or repeat the research\nor the latest revision\nrebuild from report.json offline
note right of fresh
  An incomplete API answer leaves
  no checkpoint to replay.
end note
legend bottom
  Blue = local state for one cache directory.
  A conflicting request stops before calling the API.
endlegend
@enduml
```

### Scribe pipeline stage

`./scribe.sh --judge` runs the `research` command as a stage of the recording pipeline. The pipeline passes the internal final transcript as a snapshot named after the log export, so the case matches one that `./judge.sh research --log` would create from that export. The case lives in the recording's content cache under `judge/<id>/`. The identifier is derived from the transcript, model, effort and algorithm digests: a repeated run reuses its case and a different selection starts another. The report is exported to `NAME.judge.html` beside the summary. `revise` and `render` work on that case and export file unchanged.

The report stays a separate page, linked from the summary. The summary page is narrower than the judge's tables need, and a copy embedded in the summary would go stale after a revision. The summary shows the link when the pipeline has recorded a judgment for the transcript being rendered and the report file exists.

The stage runs after the summary's paid requests and before the summary is written. A failed judgment is reported after the log and summary are saved, and the next `--judge` run on that completed pair executes only the judge. The usage guide lists [the options, requirements and output protection](../USAGE.md#debate-judge-in-the-pipeline).

<a id="d005"></a>

**D005. The judge as a stage of the recording pipeline**

```plantuml
@startuml
hide footbox
skinparam shadowing false
skinparam defaultFontColor #172B36
actor "Owner" as owner
participant "scribe.sh" as launcher
participant "Recording pipeline" as pipeline
participant "Judge CLI" as judge
participant "OpenAI Responses API" as api
owner -> launcher : -f meeting.mkv --judge
group#DBEAFE #EFF6FF Issue 14 additions
  opt Judge packages missing
    launcher -> launcher : Install src/judge/requirements.txt
  end
end
launcher -> pipeline : Process the recording
pipeline -> pipeline : Final transcript, log export\nand summary texts
group#DBEAFE #EFF6FF Issue 14 additions
  pipeline -> judge : research with the transcript snapshot,\ncase directory and meeting.judge.html
  alt Case or response checkpoint saved
    judge -> judge : Rebuild or replay locally
  else Fresh case
    judge -> api : One research request
    api --> judge : Analysis JSON and receipt
  end
  alt Judgment published
    judge --> pipeline : meeting.judge.html
    pipeline -> pipeline : Write the summary with the judge link
  else Judgment failed
    judge --> pipeline : Error
    pipeline -> pipeline : Write the summary without the link\nand report the recording as failed
  end
end
@enduml
```

## Testing Decisions

The main acceptance boundary is the public command operating on a transcript or saved case in a temporary directory. Observe its requests, exit outcome and produced files. This follows Scribe's existing tests for paid-stage reuse and protected outputs. Synthetic cases can exercise validation failures and missing evidence without disclosing recordings or spending API credits.

| Behavior | Verification performed |
| --- | --- |
| Model requests and protected revisions | Ran the commands with a mocked API, inspected the payloads, changed both editable and protected fields in a candidate, and checked the published master. A historical case exercised use of the current operational prompt during revision. Synthetic live research and revision with `gpt-6.2-sol` at low effort also completed with search enabled and disabled respectively. |
| Evidence and scores | Exercised wrong-speaker anchors, mismatched quotations, unknown IDs and out-of-range grades. Checked that a web source absent from the search trace warns without blocking the report. Checked weighted totals, numeric zero, null grades, missing positions and empty comparison sets. |
| Real excerpt | Research with `gpt-6.2-astra` at high effort on ten verbatim, nonconsecutive turns from two speakers initially failed the speaker-ownership check. A fresh request with clearer attribution instructions passed. Selected findings were checked against original publications. A subsequent revision with the same model at low effort changed one score rationale, used zero web searches and retained the evidence records and numerical scores. |
| Layout and navigation | Compared the generated page with the approved reference in Firefox at 390 and 1,200 CSS pixels. Checked the twelve views, seven table layouts, repeated cards, internal anchors, expandable transcript links and uncertainty display. The excerpt check also exposed the need to distinguish selected turns from full recording duration and to resolve hosted Markdown citations to source IDs. |
| Recovery and reproducibility | Interrupted local publication after a completed response and replayed it. Rejected a conflicting request for an occupied destination. Two offline renders and a repeated research command against the saved case produced byte-identical case files with outbound connections blocked. |
| Report language | Checked detection on English and Russian transcripts, the 51% boundary, a transcript in neither script, an unsupported `--language` value, and that the detected and the explicit language reuse one saved case. |
| Pipeline stage | With a mocked API, ran recordings through the pipeline with `--judge`: stage order, the summary link, a failed judgment followed by a judge-only retry, a judgment without a summary, a protected foreign report, option checks before processing, and rendering the saved case with the standalone command. Ran the launcher against a stand-in environment. |
| Cache directory and in-place revision | With a mocked API, ran research, two successive revisions and their repeats through the public commands. Checked the request count, the replaced masters kept under `revisions/`, a branch started from a restored master, the checkpoint after a rejected revision, named HTML exports and the refusal of a directory holding other files. Ran the launcher against a stand-in environment and against a synthetic case. |

The live checks establish that the complete workflow and register links worked on the samples. Judgment quality on other debates still depends on the transcript and the evidence available. The recorded runs, model settings and returned usage are on the existing issue. [Initial integration verification](https://github.com/Igx22/scribe/issues/12#issuecomment-7373880794) · [Excerpt, layout and offline verification](https://github.com/Igx22/scribe/issues/12#issuecomment-7374886784).

## Out of Scope

Audio recognition, diarization, transcript repair and recording summaries belong to Scribe's recording pipeline. The judge starts at the supplied transcript. Its numerical comparisons cover the three named axes separately. The supported unit for a new external fact-check is a research case. The supported unit for an editorial or scoring revision is an allowed selection within a saved case.

## Further Notes

For the implementation, start with the [CLI](../../src/judge/cli.py), [request and revision rules](../../src/judge/api.py), [case validation](../../src/judge/model.py) and [case publication](../../src/judge/bundle.py). The [operational algorithm](../../src/judge/prompts/algorithm.md) and [response schema](../../src/judge/report.schema.json) define the model contract.

For report design, consult the [section data builder](../../src/judge/render.py), [HTML shell](../../src/judge/report.html) and [section templates and styles](../../src/judge/sections). The [judge tests](../../tests/test_judge.py) and [design decision](../adr/0002-debate-judge-decisions.md#a-debate-judgment-owns-its-evidence-separately-from-its-layout) cover the behavior future changes must preserve.
