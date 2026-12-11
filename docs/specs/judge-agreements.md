# Debate judge: agreements between the speakers

Specification, implemented in framework and algorithm version 2.3, tracked in [#41](https://github.com/Igx22/scribe/issues/41). It changes the judging method described in the [framework](judge-framework-2.3.md) and the [judge specification](ai-debate-judge.md).

## Problem Statement

A long, loose conversation rests on statements that both speakers take for granted. "Finding a developer job abroad is about ten times harder for a newcomer" is said by one speaker, accepted by the other, and then used as a ground by both. Today the judge handles it like any other claim. It cannot be verified as stated, so the argument built on it loses evidence credit, although neither speaker contested it.

The opposite case is handled in a way that hides the dispute. When the speakers end on the same answer, each receives the grades of the final adopted position. An agreed issue then adds the same points to both totals. The totals grow, the difference between the speakers stays the same, and the reader cannot tell from the scoreboard how much of the conversation was a dispute at all.

The reader also has no single place that shows what the speakers hold in common and where they differ.

## Solution

The judge grades the disagreement and records the common ground beside it.

An **agreement** is a fact, an argument or an answer to an issue that the speakers explicitly share. The judge records each one, checks it like any other statement and writes what it found. No speaker earns a grade for an agreement. On the issues that remain disputed, grades are given as if the agreed facts and arguments were true, and the report shows next to each of them what the judge's own check found.

The report gets a new section, "Agreed", after the scores and before the issue analysis. It holds three tables. The example below is a short dispute between Alice and Bob about moving abroad for work.

**Agreed facts.** Checked by the judge. They earn no points.

| ID | Agreed wording | Who agreed and where | Status | Judge's finding | Used in |
| --- | --- | --- | --- | --- | --- |
| `AGR1` | Finding a developer job abroad is about ten times harder for a newcomer than at home. | Alice stated it (`TURN4`), Bob accepted (`TURN5`) | `not_verifiable_as_stated` | "Ten times" has no unit and no comparison group. The direction is plausible; no measurement was found. | `ISSUE1`, `POS1`, `POS2` |
| `AGR2` | Video calls keep part of the contact with relatives, but not the help given in person. | Bob stated it (`TURN9`), Alice narrowed it (`TURN10`), Bob accepted the narrower wording (`TURN11`) | `supported` | Regular long calls between relatives are documented (`SRC3`). | `ISSUE2` |
| `AGR3` | Sound travels faster in air than in water. | Alice stated it (`TURN14`), Bob accepted (`TURN15`) | `refuted` | Sound is several times faster in water (`SRC5`, general knowledge). | `ISSUE1`, `POS1` |

**Agreed arguments.** Checked by the judge. They earn no points.

| ID | Argument | Who agreed and where | Status | Judge's finding | Used in |
| --- | --- | --- | --- | --- | --- |
| `AGR4` (`ARG6`) | A lower rent leaves more of the same salary, so the cost of housing belongs in the comparison. | Bob gave it (`TURN20`), Alice accepted (`TURN21`) | `supported` | The step is arithmetic (`DERIV1`). | `ISSUE1` |

**Agreed issues.** Checked by the judge. No grades are given.

| ID | Question and shared answer | Who agreed and where | Status | Judge's finding |
| --- | --- | --- | --- | --- |
| `AGR5` (`ISSUE2`) | Does moving abroad end daily help between relatives? Both: help in person becomes hard, contact remains. | Both stated it (`TURN10`, `TURN11`) | `supported` | Bob first said that all contact ends and withdrew it in `TURN11`. The correction came from Alice. |

In this example `ISSUE2` has no grades and is outside the totals. `ISSUE1`, whether the move is worth it, is disputed and graded. Alice's position rests on `AGR1` and `AGR3`, so her grades are those she would have if both were true, and her grade cells carry a mark that leads to the two agreements and to the judge's finding that one of them is refuted.

## User Stories

1. As a reader, I want one table of what the speakers accepted from each other, so that I can see the common ground before I read the analysis of each issue.
2. As a reader, I want the judge's own finding next to each agreed statement, so that I learn when both speakers accepted something false.
3. As a reader, I want the totals to cover only what the speakers disputed, so that a lead in points means a lead in the dispute.
4. As a participant, I want a ground that my opponent accepted to count as a ground, so that I am not marked down for something nobody contested.
5. As a participant, I want to see which of my grades rest on an agreed statement that the judge did not confirm, so that I know what to recheck.
6. As a maintainer, I want the model to decide what is agreed and to return it as structured records, so that Python only validates and lays out the report.

## Implementation Decisions

### The judge grades the disagreement

This is the principle the framework will state, in these words or close to them:

> A grade says how one speaker's answer stands against another's. Where the speakers explicitly hold the same fact, argument or answer, there is nothing to compare, and nobody earns a grade for it. The judge still checks every such item and reports what it found. On the questions that remain disputed, grades are given as if the agreed items were true. The scoreboard therefore measures who was right about what the speakers argued over. It does not measure how much of the conversation was true.

The consequence is accepted on purpose. A disputed position can receive a high correctness grade although it rests on an agreed statement that the judge refuted. The report keeps this visible in three places: the status and the finding on the agreement, a mark on every grade that rests on it, and the verdict text.

Two alternatives were considered and rejected by the owner. Leaving agreed statements unchecked would hide from the reader that both speakers accepted something false. Grading correctness by the judge's check alone, while taking the agreement as given only for evidence and logic, would bring back into the score a matter that neither speaker contested.

### What counts as an agreement

The existing rule stays as it is: silence, a change of topic, politeness and a missing reply are not a concession. An agreement needs words from every speaker who shares it. Three forms are recorded.

| Form | What happened |
| --- | --- |
| `mutual` | Each speaker stated it on their own. |
| `accepted` | One speaker stated it and the other explicitly accepted it. |
| `refined` | One speaker stated it, the other changed the wording, and the first accepted the changed wording. The agreement holds the final wording. |

The following are not agreements: an acceptance for the sake of argument ("let us say so"), an acceptance in uncertain speech or with an uncertain speaker label, and an acceptance that the same speaker later withdrew. "I agree with your conclusion" does not accept every argument given for it. The final state of the conversation decides.

An issue is agreed when every speaker who holds a position on it ends on the same answer. With three or more speakers, a fact or an argument may be shared by some of them; the record names those speakers, and it is taken as given only for their positions.

### Checked like any other statement

The judge checks the agreed wording with the same procedure and the same statuses as a claim: `supported`, `supported_with_correction`, `refuted`, `conflicting_evidence`, `insufficient_evidence`, `not_verifiable_as_stated` or `not_checked`. It links the evidence and writes a finding. Settled common knowledge and the temporal rules apply unchanged.

The claims from which an agreed fact was formed keep their own status. This matters for a refined agreement: the first, broader claim can be refuted while the agreed, narrower wording is supported.

### What an agreement does to the grades

| Kind | Effect |
| --- | --- |
| Agreed issue | Every position on the issue has no CORR, EVID or LOG grade, with the agreement as the reason. The issue is outside all three totals and outside the budget that coverage is measured against. The history of position versions stays: who first erred and who supplied the correction. |
| Agreed argument | The argument has no local EVID or LOG grade. Its premise check stays. |
| Agreed fact or argument used in a disputed issue | It is taken as given on all three criteria for the positions of the speakers who share it. Its truth or falsity, as found by the judge, neither raises nor lowers a grade. Each such position lists the agreements its grades rest on. |

Under the present method a speaker who concedes receives the grades of the adopted position, so the lead on that issue already disappears. The new rule removes the issue from the totals in place of adding equal points to both sides.

The verdict names a winner on the disputed issues only and reports the common ground separately.

<a id="d001"></a>

**D001. Where agreements enter the judging procedure**

```plantuml
@startuml
skinparam shadowing false
skinparam defaultFontColor #172B36
skinparam activityBackgroundColor #FFFFFF
skinparam activityBackgroundColor<<added>> #DBEAFE
start
:Reconstruct issues, positions,\narguments and claims;
:Record every explicit agreement\nas a fact, an argument or an issue answer; <<added>>
:Check claims against sources\nand derivations;
:Check every agreed wording the same way,\nwrite its status and the judge's finding; <<added>>
partition "Grade one issue" {
  if (Do all speakers end\non the same answer?) then (yes)
    :Give no grades,\nthe issue leaves the totals; <<added>>
  else (no)
    :Take as given the agreed facts and\narguments the positions rest on; <<added>>
    :Grade CORR, EVID and LOG\nfor each position;
    :List on each position the\nagreements its grades rest on; <<added>>
  endif
}
:Python validates the answer, sums the\ndisputed issues and lays out the report;
stop
legend bottom
  Blue = added by this specification. White = existing behaviour.
endlegend
@enduml
```

### The model decides, Python lays out

Every decision about the dispute stays with the model: what is agreed, in which form, with which wording, what the check found, which grades are absent and which positions rest on which agreements. The model returns them as records. Python validates the references, sums the grades that exist and renders the section.

The analysis gets a new collection, `agreements`, and each position gets `agreement_refs`.

```json
{
  "id": "AGR1",
  "kind": "fact",
  "issue_id": "ISSUE1",
  "record_ids": ["CLAIM4"],
  "speaker_ids": ["SPK1", "SPK2"],
  "wording": "Finding a developer job abroad is about ten times harder for a newcomer than at home.",
  "form": "accepted",
  "turn_refs": ["TURN4", "TURN5"],
  "verification_status": "not_verifiable_as_stated",
  "evidence_refs": [],
  "judge_note": "\"Ten times\" has no unit and no comparison group."
}
```

| Field | Content |
| --- | --- |
| `kind` | `fact`, `argument` or `issue`. |
| `issue_id` | The issue the agreement belongs to. For kind `issue` it is the agreed issue. |
| `record_ids` | For a fact, the claims it was formed from, at least one. For an argument, the one `ARG` record. For an issue, empty. |
| `speaker_ids` | The speakers who share it, at least two. |
| `wording` | The final agreed wording. For an issue, the shared answer. |
| `form` | `mutual`, `accepted` or `refined`. |
| `turn_refs` | The turns where it was stated and accepted, with at least one turn spoken by each listed speaker. |
| `verification_status`, `evidence_refs` | The judge's check of the wording, with the same values and the same links as a claim. |
| `judge_note` | The judge's finding in prose. |

### What changes in report.json

Only the `analysis` object changes. The transcript and method snapshots, the run history and every existing record keep their shape. There are two new fields and two rules about values that already exist.

1. **New collection `analysis.agreements`**, placed after `groups`. It holds one record of the shape above for each agreement and is an empty list when the speakers agreed on nothing.

2. **New field `agreement_refs` on every position.** It lists the agreements whose truth the position's grades take as given, and is an empty list for most positions.

   ```json
   {"id": "POS1", "issue_id": "ISSUE1", "speaker_id": "SPK1", "agreement_refs": ["AGR1"]}
   ```

3. **A position on an agreed issue has `null` on all three criteria.** The score object keeps its three fields, and the rationale names the agreement.

   ```json
   "scores": {
     "CORR": {"value": null, "confidence": "High",
              "rationale": "The speakers end on the same answer (AGR5), so this position is not graded."},
     "EVID": {"value": null, "confidence": "High", "rationale": "The same reason as for CORR."},
     "LOG": {"value": null, "confidence": "High", "rationale": "The same reason as for CORR."}
   }
   ```

4. **An agreed argument has `null` local grades.** Its other fields, the premise check among them, stay.

   ```json
   {"id": "ARG8", "evid": null, "logic": null}
   ```

The examples show only the fields that matter here; the real records carry all their fields. The model fills in all four. A reader of the file can therefore tell an agreed issue from an unresolved one without the renderer: the issue is named by an agreement of kind `issue`.

Python rejects an answer in which an agreement refers to an unknown record, names fewer than two speakers, or has a checked status without an evidence reference, a listed speaker has no turn among `turn_refs`, a position on an agreed issue carries a numeric grade, an agreed argument carries a local grade, or a position refers to an agreement its speaker does not share. These are checks of consistency. Python never infers an agreement.

A claim's `evidence_refs` may name an agreement beside its sources and derivations, when the check of the claim takes that agreement as given; the claims table then links to it. An agreement's own `evidence_refs` name sources and derivations only.

The new shapes are `TypedDict`s in `judge.model` and mirror `report.schema.json`, as the existing records do.

### Report section and marks elsewhere

The section `agreed` is the thirteenth section view and the eighth navigation target. It sits after the scores and before the issue analysis, and holds the three tables shown under "Solution". A table without rows is left out. A report without agreements shows the section with one line that says none were recorded, so the navigation stays the same in every report.

The status column shows the machine-readable status and its localized label, as the claims table does. The finding passes through the same filter as other prose, so record and turn IDs become links, and a cited turn in the transcript links back to the agreement.

| Section | Change |
| --- | --- |
| Scores | The row of an agreed issue shows "agreed" with a link to its record in place of dashes. The paragraph on how totals are counted says how many issues are agreed and outside the comparison. A grade of a position with `agreement_refs` carries a mark that links to those agreements; the mark is stronger when one of them has a status other than `supported` or `supported_with_correction`. |
| Issue cards | The card of an agreed issue says so in one line under the question, with the "agreed" tag and the shared answer. The status of the judge's check and its finding stand where the ruling is. The scorecard shows dashes. |
| Claims | A claim named in an agreement shows "agreed" with the link beside its own status. |
| Arguments | An agreed argument shows "agreed" with the link in place of its local grades. |
| Sources and derivations | The linked-records column also lists the agreements that cite the source or derivation. |

`./judge.sh show --grades` prints "agreed" with the record ID for an agreed issue.

### Revision, saved cases and reuse

A revision may rewrite an agreement's `judge_note`, selected by `--edit agreed` or by the record ID. The kind, wording, speakers, turns and status are protected, as claim statuses are. A score edit cannot place a grade on an agreed issue. Deciding again whether something was agreed requires a new `research` case.

A case saved before this change has no agreements. It loads as a case with an empty list, renders with the empty section and stays revisable.

The operational prompt and the response schema are part of the request fingerprint and of the pipeline's case identifier. After this change a repeated `research` on an existing cache directory stops as a different request, and `./scribe.sh --judge` on a finished recording creates a new case with one paid request. Earlier cases and reports stay where they are.

### Documents that change with the method

| Document | Change |
| --- | --- |
| Framework | Becomes version 2.3 under a new file name, with the links to it updated. The text of each change is under "Framework text, section by section" below. |
| `algorithm.md` | Stage 3 records agreements and keeps the rule on silence. Stage 5 checks agreed wordings. Stage 6 gives no grades to agreed issues and arguments and takes agreed grounds as given. Stage 7 and the verdict rules count disputed issues only. The audit list and the structured-response section name the new records. Example E is rewritten: after an explicit correction the issue is agreed and ungraded, and the history is reported. |
| ADR 0002 | One entry: the judge grades the disagreement, with the trade-off and the two rejected alternatives. |
| `GLOSSARY.md` | The term "agreement" (`AGR1`). |
| Judge specification | The record collection, the thirteenth section view, the revision boundary and the scoring text. |
| `docs/agents/map.md`, `docs/USAGE.md` | The new section folder and the framework file name. |

### Framework text, section by section

The wording below is what the framework will say, or close to it. Sections 3, 4, 6, 7, 10, 14 and 15 do not change.

**Header and file name.** The version becomes 2.3 and the file `judge-framework-2.3.md`.

**Section 2, "What the judge measures".** Today the section describes the three criteria and says nothing about what the speakers share. One paragraph is added:

> A grade says how one speaker's answer stands against another's. Where the speakers explicitly hold the same fact, argument or answer, there is nothing to compare, and nobody earns a grade for it. The judge still checks every such item and reports what it found. On the questions that remain disputed, grades are given as if the agreed items were true. The scoreboard therefore measures who was right about what the speakers argued over. It does not measure how much of the conversation was true.

**Section 5, "Core entities and relationships".** One row is added to the table of entities and one to the table of identifiers:

> **Agreement** (`AGR1`): a fact, an argument or an answer to an issue that the speakers explicitly share. It holds the agreed wording, who stated and who accepted it, and the judge's verification status and finding.

**Section 8, "Evidence and fact-checking standards".** A subsection is added:

> **Agreed statements.** An agreed wording is checked by the same procedure and receives the same verification status as a claim. The claims it was formed from keep their own status: a first, broader claim can be refuted while the agreed, narrower wording is supported.

**Section 9, "Scoring rubric".** Today a false premise counts against the speaker who used it: "A false premise affects factual correctness and evidential support; it does not by itself lower LOG." That stays true for a premise the other speaker contested or did not accept. One rule is added for all three criteria:

> An agreed fact or argument that a disputed position rests on is taken as given for CORR, EVID and LOG. What the judge found about it neither raises nor lowers a grade. The finding is shown on the agreement, and the grade carries a mark that leads to it.

**Section 11, "Weights, budgets, and aggregation".** One sentence is added to the rules on comparison sets:

> An agreed issue has no grades. It is outside all three totals and outside the budget that coverage is measured against.

**Section 12, "Objections, corrections, and position changes".** This is the main change. Today the section says:

> The main scorecard uses the final position explicitly adopted by the participant.

> If both participants converge on a correct final position, report convergence and the history rather than manufacturing a final disagreement.

A speaker who concedes therefore receives the grades of the adopted position, the same as the speaker who was right. The two sentences are replaced by:

> When every participant with a position on an issue ends on the same answer, the issue is agreed and nobody is graded on it. Report the history: the original error, the correction, and who supplied the decisive objection. On an issue that stays disputed, the scorecard uses the final position each participant explicitly adopted.

The sentence "Silence, interruption, topic change, or absence of further objections is not a concession" stays, and so does the rule against a bonus for admitting a mistake. One sentence is added after the first:

> An acceptance for the sake of argument, an acceptance in uncertain speech, and an acceptance the speaker later withdrew are not agreements.

**Section 13, "Reporting and interpretation".** The description of the report order gains the section on agreements, after the summary tables and before the analysis of each issue. The concise ruling names a winner on the disputed issues only and reports the common ground separately.

## Testing Decisions

The work is done when both kinds of test below pass: the mocked unit suite for what Python owns, and the live rubric cases for what the model owns.

The mocked unit suite needs no API key. Existing tests change where they build an analysis by hand, because every analysis now carries `agreements` and every position `agreement_refs`. New tests are added for the new behaviour.

| Test file | What changes or is added |
| --- | --- |
| `tests/test_judge.py`, existing | The shared analysis fixture gains the two new fields. The test that keeps the `TypedDict`s aligned with `report.schema.json` covers the agreement record. The test of the section files expects thirteen sections. |
| `tests/test_judge.py`, new: validation | One test per rejected answer: an unknown record or turn in an agreement, a listed speaker with no turn among `turn_refs`, fewer than two speakers, a numeric grade on an agreed issue, a local grade on an agreed argument, a position that refers to an agreement its speaker does not share, a checked status without evidence. |
| `tests/test_judge.py`, new: totals | An agreed issue beside a disputed one: the totals, the maximum and the coverage count the disputed issue only. A case where every issue is agreed shows dashes and divides by nothing. |
| `tests/test_judge.py`, new: rendering | The three tables with their rows, a table without rows left out, the empty section with its one line, the "agreed" tag in the scores, claims and arguments tables and on the issue card, and the mark on a grade that rests on an agreement, stronger when the judge did not confirm it. Two renders of one case produce identical bytes. |
| `tests/test_judge.py`, new: saved cases and revision | A case saved without agreements loads and renders. A revision may change an agreement's `judge_note`; a candidate that changes its kind, wording, speakers, turns or status, or that grades an agreed issue, leaves the saved judgment as it was. |
| `tests/judge_anchors_check.cjs` | The path a reader clicks: from an agreement to the turn it cites, where the folded transcript group opens, and back from that turn to the agreement. |
| `tests/test_judge_show.py` | `show --grades` prints "agreed" with the record ID for an agreed issue, and `show --totals` matches the report's scoreboard when an agreed issue is present. |

The live rubric cases cover what the model owns. Three existing cases expect grades after an agreement and change their expectations: `09-agreement`, `10-correction` and `29-changes-of-mind`. Each then expects no grades on the agreed issue, an agreement record with the right status and the history of the correction.

| New case | Expected behaviour |
| --- | --- |
| Both accept a false fact and dispute nothing | No grades. One agreement with the status `refuted`. |
| Both accept a false premise and dispute the conclusion | The positions are graded as if the premise were true. The position that uses it lists the agreement. The agreement has the status `refuted`. |
| One speaker states a fact and the other changes the topic | No agreement. The claim is checked and graded as today. |
| One speaker accepts "for the sake of argument" | No agreement. |
| A refined wording | The agreement holds the narrower wording. The first, broader claim keeps its own status. |
| One agreed issue beside one disputed issue | The totals count the disputed issue only. |

The live run sends one paid request per case without web search. The published examples are regenerated after the owner accepts a full run.

## Out of Scope

The rule that silence is not a concession does not change. The judge does not ask the speakers to confirm an agreement and does not infer one from behaviour. Pairwise totals for three or more speakers stay as they are. Re-judging recordings that already have a report is tracked separately in [#35](https://github.com/Igx22/scribe/issues/35).

## Further Notes

The work has a natural order. The framework and the operational prompt come first, together with the schema and the validator, because the rubric cases need all three. The report section and the marks follow and can be developed on a hand-written case. The live rubric run comes last, and its result decides whether the wording of the prompt needs another round.
