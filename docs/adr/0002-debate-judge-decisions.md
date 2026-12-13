# Debate judge design decisions

The key decisions about the debate judge, split from the [key design decisions](0001-key-design-decisions.md)
of the recording pipeline. Each entry says what was decided and why; the
[judge specification](../specs/ai-debate-judge.md) says what the judge does. Replace an entry when its
decision changes. Terms follow the [glossary](../../GLOSSARY.md).

## Running the judge and keeping its results

### A debate judgment owns its evidence separately from its layout

A standalone judgment snapshots the selected transcript, methodology and structured findings so its HTML and section data can be rebuilt offline. Each online run returns one complete analysis. A revision reuses the evidence cutoff, applies only the selected decisions and their dependent interpretations, and replaces the judgment in its cache directory while keeping the one it replaced.

### A judge report prices its requests when it is rendered

The usage block estimates the cost of the saved runs from the price list of the day the report is rendered, and names the date of those rates. Saving the rates in each run was rejected for now: it changes `report.json`, and a rate changes only when the provider reprices a model that keeps its name. A rebuilt report can therefore show another estimate for the same judgment, and a model must stay in the price list for as long as cases that used it are rendered.

### The debate judge is an opt-in stage with a separate report

`--judge` runs the judge on the internal final transcript and publishes `NAME.judge.html` beside the summary, which links to it. A tab embedded in the summary was rejected: the judge's tables need a wider page, and an embedded copy would go stale after a revision. The judgment is the costliest request, so it never runs by default, its failure never cancels the log or summary, and a completed pair gains a judge report without being rewritten.

## Judging method

### A judge issue stays broad and need not have a sharp success criterion

An issue groups the statements around one question as the participants actually argued it, even when the question is loosely bounded and no single test would settle it. Requiring every issue to name the exact point of difference and a criterion of success was rejected: real conversations rarely supply one, and cutting finer turns a two-hour recording into dozens or hundreds of issues with too few turns each to judge. The cost is accepted: positions on a broad issue are often each partly right, and this rule has no live rubric case.

### An objection to the other speaker's support is not a position

A participant who only objects to the support for a claim receives no grades on that issue: the objection is assessed on the argument it attacks, the issue's question stays on the thesis, and a denial remains a position graded at the scope of the thesis it denies. Before this rule the judge gave an objection full grades and a committed denial on the same kind of ground low ones, so the less a participant claimed the more he scored. Grading the objector on logic alone and showing his grades outside the totals were rejected: the first still lets a wrong answer be followed by a perfect logic total, and the second needs a new report field. The cost is accepted: a claim met only by an objection leaves the pairwise totals.

### The judge grades the disagreement, not what the speakers share

A fact, an argument or an answer that the speakers explicitly share is recorded as an agreement, checked like any claim and shown with the judge's finding, and nobody is graded on it: positions on an agreed issue have no grades and the issue leaves the totals, while on a disputed issue the grades take the agreed items as true even when the judge refuted them. Leaving agreements unchecked was rejected because it would hide that both speakers accepted something false, and grading correctness by the judge's check while taking agreements as given only for evidence and logic was rejected because it would score a matter nobody contested. The cost is accepted: a disputed position can earn a high correctness grade on a premise the judge refuted, which the report keeps visible on the agreement, on a mark in the judge's checks of each issue whose grades rest on it and in the verdict.

### Thesis clarity is a written note, not a grade

Beside each position the judge describes in words what the participant made clear about the thesis and what stays open. A numerical clarity axis was considered and rejected: a number says a thesis is unclear without saying what is unclear, and it would be tempting to add it to totals that are about correctness and support. CORR, EVID and LOG stay the only numerical axes.

### What a dispute hinges on and what would resolve it are the judge's own reading

The judge may say which assumption a disagreement turns on and propose a test that would settle it without transcript turns that show the participants saw it that way. A rule that such statements count only when the conversation confirms them was rejected: participants seldom name their own cruxes or agree on a test, so the rule would leave these fields empty where a reader finds them most useful. They are therefore read as the judge's opinion, not as something the participants said or agreed to, and no rubric case checks them.

## Checking the method

### The live rubric cases run on Sol, not on a cheaper model

The live rubric cases use `gpt-6.2-sol` at medium effort. On one run of thirteen cases it matched every expected grade, while `gpt-6.1-terra` gave evidence credit for a bare denial and partial correctness for a false alternative, and `gpt-6-luna` returned one answer in thirteen that failed the judge's own validation. Both cheaper models were rejected: with them a failing case raises a question about the model instead of the method, and a full run on Sol costs well under a dollar. Sol is not immune to the validation failure either: it returned one such answer in twenty-seven cases. These are observations from single runs, not a benchmark.

### The judged rubric examples are one complete run, published on request

The repository keeps the HTML report of every rubric case from one full run of the current `algorithm.md`, with an index of expected and received grades, and a case whose grades differ is published with the difference rather than left out. Publishing on every run was rejected because each paid run rewrites all the reports, and keeping only matching cases would present the judge as more reliable than the run showed. The reports are served by GitHub Pages, because github.com shows an HTML file as source; `report.json` is not committed, as each copy repeats the whole algorithm.

## Evidence and citations

### The fact-checking instructions lean toward disconfirming evidence on purpose

The verification stage carries a block of research instructions that tells the judge to look for evidence making its initial conclusion less reassuring, and lists checks from health and regulatory fact-checking for every dispute. A review proposed rewriting it into a symmetric, domain-neutral rule; that was rejected, because the block is a prompt the owner has used for fact-checks in contested areas with good results, and no judged case has shown it to mislead.

### The judge may accept settled common knowledge without a search, under a label

A fact that a standard encyclopedia states without qualification, that does not change with time and on whose precise wording the verdict does not turn may be taken from the model's general knowledge, with or without web search. It is recorded as its own kind of source and the report says that no source was consulted. Requiring a search for every such fact was rejected as cost without accuracy, and forbidding general knowledge when search is off left elementary historical facts ungraded; the label keeps a recalled fact from passing as a verified one.

### A judge citation missing from the search trace warns and never blocks

The judge compares each cited web URL with the request's search trace by host and path. For a miss it prints a warning and marks the source in red in the report, so the reader sees it too; the report is published as returned. A blocking check was rejected: the trace records pages under tracking query strings that the model drops from its citations, and one such mismatch withheld a completed research response, the costliest request of a run, on every replay.

### A judge citation names a registered source only up to the URL fragment

The report turns a Markdown citation left by hosted search into a source ID when its URL equals a registered source URL once the fragment is dropped; any other cited page stays a plain link to itself. Matching by host and path, as the search-trace warning does, was rejected: registered sources use the query string as the page identity, and attributing a citation to the wrong source is worse than leaving it unattributed.
