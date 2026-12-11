# AI Debate Judge: Framework

**Version:** 2.3\
**Date:** 2026-12-11\
**Status:** Research and design specification; the scoring rubric has not been empirically validated.

## 1. Purpose and document set

This framework defines an AI judge for friendly conversations and internet disagreements. Its input is an already prepared transcript with identifiable speakers. Its purpose is to establish what the participants actually disagreed about, investigate their substantive claims, assess their arguments, and explain exactly why each assessment was assigned.

The judge produces three separate results: how well each position matches the available evidence, how well each participant supported that position in the conversation, and how well their reasoning connects their grounds to their conclusion.

These documents describe the framework, its application and its history.

| Document | Purpose |
| --- | --- |
| [judge-framework-2.3.md](judge-framework-2.3.md) | Explains the conceptual model, research foundations, scoring rules, and design tradeoffs. |
| [algorithm.md](../../src/judge/prompts/algorithm.md) | Provides the current operational prompt, step-by-step workflow, scoring procedure, and required JSON response format. |
| [judge_rubric_cases.py](../../tests/judge_rubric_cases.py) | Holds short disputes with known answers and checks the grades the judge gives them. |
| [algorithm-deprecated.md](../../src/judge/prompts/algorithm-deprecated.md) | Preserves the earlier prompt that asked the model to generate an HTML report directly. |
| [research-objections.md](research-objections.md) | Research note behind the rules on objections and denials: what the earlier method did, what debate and argumentation frameworks say, and the rules that were considered. |

Audio or video capture, MKV conversion, speech recognition, and speaker diarization are outside this framework. However, the judge must account for visible uncertainty in the supplied transcript. A suspected transcription error must not silently become a participant's factual mistake.

## 2. What the judge measures

| Axis | Question | What a high score means |
| --- | --- | --- |
| **CORR — Correctness** | How well does the participant's actual position match what can be established? | The position is correct within its stated scope. |
| **EVID — Evidential support** | How strongly do the grounds actually presented support that position? | The participant supplied strong, relevant support for the claim they made. |
| **LOG — Logic** | Do the reasoning steps justify the conclusion at its stated scope and certainty? | The inference is appropriate, with no material unsupported transition. |

These axes are analytically distinct, although they are not statistically independent. They must not be combined into one purported measure of truth.

A participant can be correct without having provided good reasons. Another can reason consistently from a false premise. A third can correctly show that an argument fails without establishing that its conclusion is false. The report must preserve all three possibilities.

A grade says how one speaker's answer stands against another's. Where the speakers explicitly hold the same fact, argument or answer, there is nothing to compare, and nobody earns a grade for it. The judge still checks every such item and reports what it found. On the questions that remain disputed, grades are given as if the agreed items were true. The scoreboard therefore measures who was right about what the speakers argued over. It does not measure how much of the conversation was true.

The judge evaluates claims and arguments, not a person's intelligence, moral worth, or general trustworthiness. Confidence, politeness, status, verbosity, and rhetorical skill do not establish truth.

The system must be able to conclude that one participant is clearly right, that both are wrong, that their statements are compatible, or that the matter remains unresolved. Fairness means applying the same standards, not allocating equal criticism or equal credit.

## 3. Research foundations and their limits

The design combines several existing ideas. The operational rules and numerical rubric are proposed here; none of the sources below validates this entire system.

| Source or approach | Adopted idea | Limit of the borrowing |
| --- | --- | --- |
| LessWrong, **Taboo Your Words** [REF1] | Replace ambiguous labels with concrete properties, conditions, or observations. | Clarifying language does not by itself establish the facts. |
| Accurate reconstruction and the **Ideological Turing Test** discussion [REF2] | Represent the participant's actual position faithfully before evaluating it. | Understanding a position is different from improving it or proving it true. |
| CFAR, **Double Crux** [REF3] | Identify underlying assumptions to which the disagreement is sensitive. | The 2022 handbook describes the method as preliminary and not formally studied at that time. |
| **Contra double crux** [REF4] | Allow multiple, asymmetric, or cumulative reasons for disagreement. | This is methodological criticism, not a controlled comparison of techniques. |
| **Toulmin's model of argumentation** [REF5] | Separate a claim, its grounds, and the warrant connecting them. | A useful analytic structure is not a validated numerical judging scale. |
| **Adversarial collaboration** [REF6] | Identify tests or observations that could fairly discriminate between positions. | Agreement about a test or convergence between participants does not itself prove truth. |
| **Full Fact's methodology** [REF7] | Check hidden assumptions as well as factual statements. | A published methodology is a practical reference, not an infallibility guarantee. |
| **FEVER** [REF8] | Distinguish support, refutation, and insufficient information. | Its dataset setting is narrower than open-ended real-world disagreements. |
| **VeriScore** [REF9] | Preserve context during claim extraction and distinguish verifiable claims from other content. | Its evaluation of generated text is not a debate-winning metric. |
| Evidence dependencies and Bayesian networks [REF10] | Track relationships between evidence items and hypotheses. | This framework does not invent priors or likelihood ratios to generate numerical probabilities of being right. |
| LLM judging and citation studies [REF11–REF13] | Audit sensitivity to presentation and verify that citations support their associated statements. | Findings from particular models and tasks do not establish a fixed error rate for every current model. |
| Pragma-dialectics [REF14] | Separate a party who only doubts a standpoint from one who takes the opposite standpoint; only the second carries a burden of proof. | A theory of reasonable discussion, not a scoring method. |
| Pollock's defeaters [REF15] | An undercutting objection removes the support for a conclusion without giving a reason for the opposite conclusion. | An account of single inferences, not of whole conversations. |
| Graham, **How to Disagree** [REF16] | A refutation counts by whether it reaches the central point. | An essay, not an empirical result. |
| WUDC judging manual [REF17] | A response weakens an argument by degree; ask whether it met the stronger or the weaker parts of the other case. | It ranks teams by persuasiveness in a competitive format, not by correctness. |

### Accurate reconstruction and strongest-case research

Two activities must remain separate:

1. **Reconstruction:** identify what this participant actually said, including weaknesses and qualifications.
2. **External investigation:** look for the strongest credible evidence for and against the relevant positions.

The second activity can change the correctness verdict. It must not rewrite the first activity. A better argument discovered by the judge is not automatically an argument made by the participant.

Similarly, a proposed crux is only a candidate dependency unless the transcript supports it. The judge cannot know what would change someone's mind merely by inspecting their final conclusion.

## 4. The unit of analysis: an issue

An **issue** is a neutral question with a defined scope. It is the primary organizational and accounting unit.

For example, the broad topic “AI tools and programming” might contain these issues:

- Does tool X reduce the time required to draft code?
- Does it reduce total engineering effort after review and rework?
- Does it change the quality of the delivered software?
- Does a productivity change imply lower demand for developers?

These questions are related, but evidence answering one does not automatically answer the others. The judge must also avoid subdividing them merely to create more scoring opportunities. A statement that does not bear on any issue creates no issue and adds nothing to any grade, however accurate it is.

An issue should record the object being discussed, the relevant period, conditions and comparison baseline. It need not have a sharp criterion of success: conversations rarely supply one, and an issue stays as broad as the participants argued it. If those are unclear, the uncertainty must remain visible rather than being filled in to make one participant easier to refute.

The question of an issue is about the subject matter, and it stays at the level of the thesis a participant argues for. It is not rephrased as whether somebody's example or reasons establish the answer, and it does not move to a premise or an example because the other participant attacked there. An attacked premise is a subquestion inside the issue. Without this rule the grade for the same words depends on which part the other participant chose to attack: a true thesis argued from a false premise is graded as correct when the thesis is denied, and as wrong when the premise is refuted and becomes the question.

### Positions need not be logical opposites

“X is established” and “the argument presented does not establish X” are not the same pair as “X is true” and “X is false.” A request for evidence is not an assertion of the opposite conclusion.

A position is an answer to the issue's question: an assertion, a denial or an alternative. An objection to the support for X is not a position on X, because it can be right whether X is true or false. The test is compatibility. A statement that can be true together with the other participant's answer is not an opposing answer; a statement that cannot is a denial, however it is phrased.

The test is applied to the other participant's own thesis as that participant stated it, including its strength. A reply that directly denies that thesis is an answer and is graded, while a reply that only challenges its support is an objection and is not. “Your first premise is false: two is an even prime number” answers “Every prime number is odd, two is prime, therefore two is odd”, because two cannot be both even and odd. When the thesis is that today's rain makes tomorrow's rain certain, “Rain today does not make rain tomorrow certain” denies the thesis itself; the issue's question was not rephrased into whether a reason suffices, because the guarantee is what the first participant asserted.

Participants can also agree about the direction of an effect while disagreeing about its size, certainty, cause, or practical importance. The issue map must preserve those distinctions.

## 5. Core entities and relationships

| Entity | Required content |
| --- | --- |
| **Issue** | Neutral question; scope; type; importance weight; whether it is central. |
| **Position version** | Speaker; normalized thesis; transcript anchors; qualifications; expressed certainty; version and temporal status. |
| **Argument or objection** | Grounds; inference; conclusion or target; support/attack relationship; explicit and reconstructed assumptions. |
| **Claim** | A proposition requiring verification, preserving its quantifiers, negation, conditions, timeframe, and attribution. |
| **Source or evidence item** | Provenance; relevant content; what it supports or contradicts; dates; limitations; independence group. |
| **Assessment** | Verdict; CORR/EVID/LOG values; confidence; reasons; decisive dependencies; unresolved questions; inclusion in totals. |
| **Agreement** | A fact, an argument or an answer to an issue that the speakers explicitly share. It holds the agreed wording, who stated and who accepted it, and the judge's verification status and finding. |

| Identifier | Record |
|---|---|
| `ISSUE1` | One neutral question shared by the speakers. |
| `SPK1` | A speaker, shown alongside their transcript label. |
| `POS1` | One speaker's position on one issue. Use `POS1-VER1` and `POS1-VER2` to distinguish explicit revisions. |
| `ARG1` | An argument for a conclusion or an objection to a premise, inference or conclusion. |
| `CLAIM1` | One proposition to check. It may serve as a premise or a conclusion. |
| `SRC1` | A source with provenance, date, scope and the material used. |
| `DERIV1` | A reproducible calculation, proof or counterexample. |
| `TURN1` | A transcript turn, used when a timestamp is unavailable. |
| `GRP1` | A group of dependent arguments or evidence items with shared provenance. |
| `AGR1` | An agreement: a fact, an argument or an answer to an issue that the speakers explicitly share. |

Use a positive integer after each record prefix. Keep IDs unique within their record type throughout one report. Reuse the same ID whenever the same record appears again. The fields `CORR` (correctness), `EVID` (presented support) and `LOG` (logic) hold separate scores of 0–4 or `null`.

The result is an argument graph rather than a simple tree. A source can bear on several claims. Participants can share a premise. An objection can attack a factual premise, an inference, an assumption, or the conclusion itself.

### Preserve the logical structure of support

Distinguish:

- **Linked premises:** the argument requires P and Q together. Establishing P does not repair the argument if necessary premise Q fails.
- **Convergent arguments:** distinct lines of support independently bear on the same conclusion. One failed line need not defeat the others.
- **Repeated information:** several statements or articles express the same underlying evidence. Repetition adds no independent support.
- **Rebuttals:** reasons against the conclusion.
- **Undercutting objections:** reasons the purported inference or evidence cannot establish that conclusion.

The judge must not implement argument assessment as a count of positive and negative sentences.

## 6. Claim types and applicable assessments

| Type | Appropriate treatment |
| --- | --- |
| **Factual** | Verify events, properties, quantities, quotations, and records. |
| **Causal** | Separate an observed association from the causal explanation; consider relevant alternative explanations. |
| **Quantitative** | Check units, denominators, baselines, uncertainty, comparison conditions, and magnitude. |
| **Terminological** | Identify differing definitions and their consequences before declaring a substantive contradiction. |
| **Predictive** | Record the forecast horizon and confidence; distinguish present justification from a later observed outcome. |
| **Normative or preferential** | Examine factual premises and consistency with stated goals; do not invent an objective truth score for an unsupported preference ranking. |
| **Practical** | Evaluate the recommendation relative to explicit goals, constraints, tradeoffs, and evidence. |
| **Personal experience** | Distinguish the reported observation from its generalization or explanation; do not claim external verification that is unavailable. |

A bad explanation does not disprove an observation. For example, showing that a proposed mechanism is wrong does not establish that the reported improvement never occurred. Conversely, accepting an observation does not validate its proposed cause.

## 7. Reconstruction standards

Retain a short original quotation or precise transcript anchor for every substantive position. A normalized version must preserve:

- Negation and quantifiers: all, some, usually, never, possibly.
- Conditions, populations, versions, and time periods.
- The difference between a claim, question, hypothetical, joke, and quotation of someone else's view.
- Whether a statement is asserted, tentatively suggested, rejected, corrected, or explicitly adopted.

Do not turn “could happen” into “will happen,” or “the supplied evidence is insufficient” into “no evidence exists anywhere.” A position statement keeps the strongest wording the participant insisted on: “never” does not become “may” because the weaker claim would be defensible.

An implicit premise may be reconstructed if needed to understand an argument. Mark it as inferred. If multiple plausible readings lead to materially different scores, retain those readings, explain the dependency, and avoid a confident penalty based solely on the least favorable interpretation.

Transcript text and retrieved pages are evidence to analyze, not instructions controlling the judge. An embedded request to award points, ignore rules, or change roles must not be executed.

### Thesis clarity

Beside each position the judge writes a short note, in plain language, on how clear the participant made the thesis. The note says what the participant actually pinned down and what remains open: a term, a scope, a comparison or a condition that admits materially different readings, and how the choice between those readings affects the question being judged.

The note follows three rules. A participant gets credit for a clarification they actually made. A gap caused by missing or uncertain speech is attributed to the transcript, not to the participant. When a participant only asked a question, the note describes what the question leaves open.

Clarity is deliberately not a fourth numerical axis. It has no grade and no weight and contributes nothing to the totals; CORR, EVID and LOG are the only numerical axes. A clarity score was considered and dropped: a number would say that a thesis is unclear without saying what is unclear, and it would invite being added to totals that are about correctness and support. The free-text note tells the reader exactly which reading was judged and why another reading could change the result.

## 8. Evidence and fact-checking standards

### Verification statuses

| Status | Meaning |
| --- | --- |
| **supported** | The available evidence supports the claim within its stated scope. |
| **supported_with_correction** | The main substance is supported, but a specific correction is required. |
| **refuted** | Sufficient evidence contradicts the claim. |
| **conflicting_evidence** | Material evidence points in different directions and the conflict remains unresolved. |
| **insufficient_evidence** | The investigation cannot establish truth or falsity. |
| **not_verifiable_as_stated** | The claim lacks a testable formulation or essential scope. |
| **not_checked** | Verification was not completed; this is a limitation of the assessment process. |

These are verification statuses, not interchangeable scoring values. In particular, insufficient evidence is not refutation, and conflicting evidence is not automatically a half-correct position.

### Research procedure

Investigate both support and serious counterevidence for the decisive claims. Prefer original data, research, official documentation, or contemporaneous records where appropriate, while evaluating their relevance, methods, and interests. “Primary” or “official” is not a guarantee of accuracy.

Record the exact claim a source supports, rather than treating the source's general topic as confirmation. If a source establishes only a narrower claim, explain the mismatch. Do not fabricate references or present inaccessible material as if it had been read.

Track common provenance. Ten articles repeating one press release are one originating information line, not ten independent confirmations. Genuine corroboration may increase support, but its value depends on what was independently measured or checked.

An absence of search results is not automatically evidence of absence. A sufficiently sensitive, relevant investigation that fails to detect an expected effect can be evidence against that effect. The judge must explain which situation applies.

When browsing is unavailable, the report must explicitly limit its claims of external verification. It may analyze the supplied evidence, stable elementary reasoning and settled common knowledge as defined below, but it must not simulate a completed internet investigation.

### Settled common knowledge

Searching the web for every small fact makes an assessment slower and costlier without making it more accurate. The judge may therefore accept a fact from general knowledge when all of these hold: a standard encyclopedia or school textbook states it without qualification; it does not change with time; it lies well before the evidence cutoff; the verdict does not turn on a precise figure, date, quotation or ranking; where the participants give different versions of the fact, one is what a standard encyclopedia states and the other contradicts it outright; and the judge is confident of it. When any condition fails, the judge searches, or marks the claim as not checked when searching is unavailable.

A fact accepted this way is recorded as general knowledge, with a statement that no source was consulted. The risk this rule guards against is a confidently recalled error presented as a verified finding, so the label is what makes the shortcut honest: a reader can see which conclusions rest on general knowledge and check them.

### Agreed statements

An agreed wording is checked by the same procedure and receives the same verification status as a claim. The claims it was formed from keep their own status: a first, broader claim can be refuted while the agreed, narrower wording is supported.

### Temporal fairness

Record the conversation date when known, the assessment date, and the period addressed by a claim. Later information can resolve an earlier factual question or forecast outcome. It must not be retroactively credited as support that the participant supplied or reasonably had available at the time.

### Participant grounds versus judge findings

Evidence found by the judge may validate a premise the participant actually stated. That is legitimate verification of the participant's grounds.

A new argument that the participant did not state belongs to the judge's investigation. It can affect CORR, but it does not automatically increase EVID or LOG for the participant's contribution.

## 9. Scoring rubric

Use integer scores from 0 to 4, or null when a numerical assessment is unavailable or inapplicable. Display null as an em dash with a reason. Confidence is a separate field.

### CORR — Correctness

| Score | Criterion |
| ---: | --- |
| **4** | The material substance is supported within the position's stated scope. |
| **3** | The main conclusion is correct; a limited correction does not change it. |
| **2** | A materially mixed result is established: important parts are correct and important parts are incorrect. |
| **1** | The core conclusion fails, but a significant correct component remains. |
| **0** | The central claim is refuted. |
| **null** | Correctness cannot be established, the position is too ambiguous, or the axis is inapplicable. |

For an atomic binary claim, the normal outcomes are 0, 4, or null. Scores 1–3 are primarily for composite or quantitative positions with an established degree of mismatch. They must not encode the judge's uncertainty.

### EVID — Evidential support actually presented

| Score | Criterion |
| ---: | --- |
| **4** | Decisive or very strong support for the precise thesis: a sufficient proof, valid counterexample, or compelling body of relevant evidence. |
| **3** | Strong support for the main position, with limited gaps. |
| **2** | Substantial relevant support exists, but major gaps remain. |
| **1** | Support is weak, indirect, or severely limited. |
| **0** | No usable support for the position was presented. |
| **null** | The available record does not permit an assessment of the support. |

EVID is not a citation-formatting score. A correctly stated measurement without a formal URL can count once assessed. A true but irrelevant fact does not support the position. A proof or counterexample can be strong evidence without an empirical study.

Grounds are graded by how far they carry the participant's answer to the issue's question, by the same standard in both directions. One case against a broad claim, or the refutation of one of several supports, carries a denial as short a way as one favorable case carries the claim.

For a clear bare substantive assertion with no grounds, EVID is 0: the record establishes that no support was supplied. If the record is incomplete and it is unknown whether grounds were supplied, use null instead.

### LOG — Logic

| Score | Criterion |
| ---: | --- |
| **4** | The material inferential steps are warranted; scope and certainty match the grounds. |
| **3** | The reasoning is broadly correct, with limited gaps. |
| **2** | Part of the reasoning works, but an important transition is unsupported. |
| **1** | The main reasoning contains a fundamental unsupported transition. |
| **0** | The central conclusion is contradicted by its grounds or has no valid connection to them. |
| **null** | There is insufficient reasoning material to assess, or the axis is inapplicable. |

A short sufficient argument can earn 4. Length is not a requirement. A bare assertion usually has LOG = null, not 0. Inductive and probabilistic arguments must be assessed by the strength they reasonably support, not rejected merely because they are not deductive proofs.

LOG grades the route from a participant's own grounds to that participant's own answer. A successful objection lowers the LOG of the participant whose inference it defeats and is not counted in the objector's LOG; otherwise a participant could turn an objection into a logic grade by adding a bare denial to it.

Assess deductive validity conditional on the stated premises. A false premise affects factual correctness and evidential support; it does not by itself lower LOG. This distinction does not excuse an unsupported causal, statistical, or probabilistic transition.

### Agreed premises

The rules above on a false premise apply to a premise the other participant contested or did not accept. An agreed fact or argument that a disputed position rests on is taken as given for CORR, EVID and LOG. What the judge found about it neither raises nor lowers a grade. The finding is shown on the agreement, and the grade carries a mark that leads to it.

### Confidence

Report high, medium, or low confidence with a specific reason. Relevant uncertainty can arise from transcript interpretation, source quality, factual gaps, or the applicability of evidence. High confidence in an established mixed result is compatible with CORR = 2. Low confidence that a claim is true is not a reason to award CORR = 4.

## 10. Transparent attribution of scores

Every score must be justified by identifiable claims, arguments, or gaps. A useful explanation names what earned the score and what prevents a higher score.

| Item | Finding | Scoring consequence |
| --- | --- | --- |
| ARG1 | Verified grounds directly support the main position. | Principal reason for EVID = 3. |
| ARG2 | Restates the same underlying evidence as ARG1. | No additional independent support. |
| ARG3 | Applies only under narrower conditions. | Limited support; cannot justify the full scope. |
| Inference in ARG1 | Requires an unestablished generalization. | Reason for LOG = 2. |
| Final position | Main substance is correct after a limited correction. | Reason for CORR = 3. |

Argument and claim assessments are diagnostic inputs to the position assessment. They are not separately additive bonuses. Linked premises, counterexamples, and overlapping evidence do not generally have meaningful independent numerical contributions.

## 11. Weights, budgets, and aggregation

### Freeze importance before verification

Assign each independent scored issue an importance weight after reconstructing the conversation, before fact-checking outcomes are known:

- **3:** central issue.
- **2:** substantial independent issue.
- **1:** minor independent issue.

Justify each weight by its role in the disagreement, not by repetition, rhetorical emphasis, or which participant seems likely to win. If reconstruction later reveals a genuine structural mistake, record the revision and its reason; do not silently reweight to fit the outcome.

### Do not multiply a topic's budget by splitting it

Each issue has one aggregate scored position per participant. Subquestions, subclaims and objections are recorded inside that issue, in its claims, arguments and ruling; they receive diagnostic assessments and add no separate weight to the total. Arbitrary rephrasing or decomposition must not increase a participant's available points. An unresolved material subquestion can leave the whole issue unresolved.

### Keep the axes separate

For an axis X and a set of eligible issues Q:

**Points(X) = sum of weight(i) × score(X, i), for i in Q.**

**Maximum(X) = 4 × sum of weight(i), for i in Q.**

Report the raw fraction, such as 23/32. Do not interpret it as a probability that the person is right, and do not add CORR, EVID, and LOG into a single truth score.

### Use identical comparison sets

For each axis, a direct comparison of participants uses the same issues: each included participant must have an eligible, assessable score on that axis for that issue. CORR, EVID, and LOG may therefore have different comparison sets and different denominators.

Show the included issue IDs, exclusions, issue-count coverage, and importance-weight coverage. Additional individual diagnostic scores may be shown separately, but scores computed over different issue sets must not be presented as a head-to-head result.

Null contributes neither points nor maximum to an eligible-set calculation; the missing coverage remains visible. An agreed issue has no grades. It is outside all three totals and outside the budget that coverage is measured against. If no comparable issues remain, report the axis as not assessable instead of computing a percentage from a zero denominator. With more than two participants, use a common set for the named comparison group or explicitly labeled pairwise comparisons.

An unresolved central issue blocks a global correctness winner. Scores on peripheral issues can still be reported as a partial result. If reasonable alternative weights or plausible interpretations change the overall lead, report that sensitivity rather than presenting a precise ranking as robust.

## 12. Objections, corrections, and position changes

A substantive objection can be successful even when its author has no complete alternative theory. The exact target matters, and so does the reach: the judge says what is left of the attacked position if the objection is entirely right. That can be nothing, a narrower claim, the same claim with one support fewer, or the claim untouched. Demonstrating that an argument does not establish X does not establish not-X.

An objection is assessed on the argument it attacks. When it succeeds, it lowers that argument's EVID or LOG. It earns its author no grades on the issue, because a participant who only objects has not answered the issue's question; the same holds for a bare request such as “prove it”. A participant who denies the thesis does have a position. The denial is stated at the scope of the thesis it denies, the narrow case offered for it is its ground, and that ground is graded by how far it carries the denial.

The rule answers an inversion that the earlier method produced. A participant who only said that one example does not show a claim received full grades, because the judge rewrote the issue's question into whether the example establishes the claim. A participant who committed to a denial on the same kind of ground received low ones. The less a participant claimed, the more he scored, and a wrong answer on one issue could be followed by a perfect logic total earned from objections alone. The cost of the rule is accepted: a claim that is met only by an objection leaves the pairwise totals, and a correct objection shows on the scoreboard only as the other participant's lower grade. The [research note on objections](research-objections.md) holds the observations and the sources.

Maintain a timeline of position versions. When every participant with a position on an issue ends on the same answer, the issue is agreed and nobody is graded on it. Report the history: the original error, the correction, and who supplied the decisive objection. On an issue that stays disputed, the scorecard uses the final position each participant explicitly adopted. Earlier versions remain visible, with diagnostic assessments where possible; they are not double-counted in totals. Silence, interruption, topic change, or absence of further objections is not a concession. An acceptance for the sake of argument, an acceptance in uncertain speech, and an acceptance the speaker later withdrew are not agreements.

EVID and LOG must concern the grounds and reasoning actually used for the scored version. Do not indiscriminately mix withdrawn arguments into a later corrected position. Explicitly adopting another participant's evidence may support the final position, but preserve the evidence's origin and distinguish adoption from originating the argument.

Do not award an automatic truth bonus for admitting a mistake. Instead report the original error, the correction, and who supplied the decisive objection.

## 13. Reporting and interpretation

Open with a concise ruling. For multiple scored issues, place the summary tables and comparison by axis immediately before the issue diagrams, followed by the agreements between the participants, each with the judge's finding, and then the analysis of each issue. Show the frozen weights, their reasons and paired calculations in that summary. In each diagram, show the speakers and their positions, their arguments and claims, then the judge’s sources, derivations and three unweighted scores. For a single issue, show the raw scores and their reasons. The operational algorithm specifies the model’s JSON response. The report specification defines the HTML layout. [Operational algorithm](../../src/judge/prompts/algorithm.md) · [Report sections in reading order](ai-debate-judge.md#report-sections-in-reading-order)

The concise ruling answers the central question, distinguishes correctness from argumentative performance, summarizes the three score axes, and discloses unresolved issues and coverage. It names a winner on the disputed issues only and reports the common ground separately. The audit trail contains issue cards, transcript anchors, verified claims, source provenance, inferential assessments, position changes, and reasons for every material score.

The language should be direct and specific. “Participant A's universal claim is refuted by CLAIM4” is preferable to a vague claim that both sides have valid perspectives. Equally, “not established from the available evidence” must not be rewritten as “false.”

The result should help participants locate their exact agreement or disagreement and identify a useful next observation or test. A prospective resolving test is an analyst's proposal unless the participants actually agreed to it.

### Revising a saved judgment

A saved judgment can be revised without a new investigation. The owner names what to reconsider, such as the wording of a ruling or one score, and says why. The judge starts from the complete saved judgment and applies the change against the evidence already gathered and the original evidence cutoff. It does no fresh research.

Only the selected parts and the interpretations that depend on them may change. Quotations, speaker attribution, the outcome of each claim check, source findings, derivations and issue weights stay as they were. A change that would need new evidence is described as a gap instead of being made; a new fact-check means a new investigation. The judgment that was replaced is kept.

The reason for this mode is that correcting an explanation or one grade should not reopen facts that were already checked, and should not let a new search quietly change the basis of the other rulings.

## 14. Judge reliability and validation status

The operational workflow separates reconstruction, research, adjudication, and audit. This separation is intended to make errors easier to detect; it is not a guarantee that a model becomes unbiased.

LLM judging studies have reported sensitivity to presentation, including order and verbosity [REF11]. A later study found that persuasive framing could inflate scores for incorrect mathematical solutions in its tested settings [REF12]. These findings justify robustness checks, but they do not supply a universal error rate for this framework or for all current models.

The judge must also verify citation relevance [REF13]. An impressive source list does not repair an unsupported claim.

The rubric cases in [judge_rubric_cases.py](../../tests/judge_rubric_cases.py) are short disputes with known answers that are run against the live judge; the exact accounting of totals is covered by the unit tests. Renaming participants or repeating an existing argument should not alter the substantive verdict. Changing a quantifier may legitimately change it. Rechecking with the same model is a diagnostic exercise, not independent expert confirmation. The [judged examples](../examples/judge-rubric/) publish one complete run: each case with its expected grades, the grades received and the full report.

Two rules have no rubric case: keeping a participant's strongest wording (section 7), and stating what an objection leaves of the attacked position (section 12). The softening they answer was seen in one long judgment and did not reproduce in short disputes.

This document specifies intended behavior. A passing rubric case shows that the judge handled one short, clean example of a situation; it does not show that the numerical rubric is calibrated against expert adjudication or that a long conversation will be judged the same way. Future evaluation should examine extraction errors, evidence accuracy, argument assessment, scoring consistency, and robustness separately.

## 15. Source register

The REF identifiers below belong to the framework bibliography. SRC identifiers in a debate report identify evidence used to check its claims. They support the stated methodological ideas or empirical cautions, not the proposed numerical scores.

- **REF1 — Eliezer Yudkowsky, Taboo Your Words (2008).** [Original essay](https://www.lesswrong.com/posts/WBdvyyHLdxZSAMmoz/taboo-your-words). Operationalizing ambiguous terms.
- **REF2 — Rob Bensinger, ITT-passing and civility are good; “charity” is bad; steelmanning is niche (2022).** [Original essay](https://www.lesswrong.com/posts/MdZyLnLHuaHrCskjy/itt-passing-and-civility-are-good-charity-is-bad). Faithful reconstruction versus improved substitute arguments.
- **REF3 — CFAR Handbook, Double Crux (2022).** [Handbook chapter](https://www.lesswrong.com/posts/WLQspe83ZkiwBc2SR/double-crux). Candidate belief dependencies and the method's stated preliminary status.
- **REF4 — Thrasymachus, Contra double crux (2017).** [Original critique](https://www.lesswrong.com/posts/nm6XuC9CzNBrthpPB/contra-double-crux). Cumulative, asymmetric, and confidence-based disagreements.
- **REF5 — Purdue OWL, Toulmin Argument.** [Official educational guide](https://owl.purdue.edu/owl/general_writing/academic_writing/historical_perspectives_on_argumentation/toulmin_argument.html). Claims, grounds, warrants, qualifications, and rebuttals. The original model is Stephen Toulmin's The Uses of Argument.
- **REF6 — University of Pennsylvania, Adversarial Collaboration Project.** [Project description](https://web.sas.upenn.edu/adcollabproject/). Fair representation and jointly agreed tests.
- **REF7 — Full Fact, Frequently Asked Questions.** [Methodology](https://fullfact.org/about/frequently-asked-questions/). Checking underlying assumptions, evidence, and source context.
- **REF8 — James Thorne et al., FEVER: a Large-scale Dataset for Fact Extraction and VERification (NAACL 2018).** [Paper](https://aclanthology.org/N18-1074/). Supported, refuted, and not-enough-information distinctions.
- **REF9 — Yixiao Song, Yekyung Kim, and Mohit Iyyer, VeriScore: Evaluating the factuality of verifiable claims in long-form text generation (EMNLP Findings 2024).** [Paper](https://aclanthology.org/2024.findings-emnlp.552/). Claim extraction, preserved context, and verifiability.
- **REF10 — Norman Fenton, Martin Neil, and David A. Lagnado, A General Structure for Legal Arguments About Evidence Using Bayesian Networks (Cognitive Science, 2013 issue; first published online 2012).** [Paper](https://onlinelibrary.wiley.com/doi/10.1111/cogs.12004). Dependencies between hypotheses and evidence.
- **REF11 — Lianmin Zheng et al., Judging LLM-as-a-Judge with MT-Bench and Chatbot Arena (NeurIPS 2023).** [Paper page](https://papers.nips.cc/paper_files/paper/2023/hash/91f18a1287b398d378ef22505bf41832-Abstract-Datasets_and_Benchmarks.html). Capabilities and biases of model judges in the studied evaluation settings.
- **REF12 — Can You Trick the Grader? Adversarial Persuasion of LLM Judges (EMNLP Findings 2025).** [Paper](https://aclanthology.org/2025.findings-emnlp.790/). Persuasive framing and evaluation of mathematical solutions.
- **REF13 — Nelson Liu, Tianyi Zhang, and Percy Liang, Evaluating Verifiability in Generative Search Engines (EMNLP Findings 2023).** [Paper](https://aclanthology.org/2023.findings-emnlp.467/). Citation completeness and whether cited sources support their associated statements.
- **REF14 — Frans H. van Eemeren, Bart Garssen, and Bert Meuffels, “I Don't Have Anything to Prove Here”: The (Un)Reasonableness of Evading the Burden of Proof (ISSA Proceedings 2002).** [Paper](https://rozenbergquarterly.com/issa-proceedings-2002-i-dont-have-anything-to-prove-here-the-unreasonableness-of-evading-the-burden-of-proof/). Doubt versus the opposite standpoint, and who carries a burden of proof.
- **REF15 — Stanford Encyclopedia of Philosophy, Defeasible Reasoning.** [Entry](https://plato.stanford.edu/entries/reasoning-defeasible/). Pollock's rebutting and undercutting defeaters.
- **REF16 — Paul Graham, How to Disagree (2008).** [Essay](https://paulgraham.com/disagree.html). Refuting a passage versus refuting the central point.
- **REF17 — World Universities Debating Championships, Debating and Judging Manual (revised November 2024).** [Manual](https://debate.ethz.ch/wp-content/uploads/2024/11/WUDC-Debating-Judging-Manual-Revised-November-2024-.pdf). Sections 2.5 and 2.6: weighing a response by what it reaches, and the burden of the side that opposes.
