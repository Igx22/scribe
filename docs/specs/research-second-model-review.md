# A Second Model as Reviewer of the Judgment and of Its Fact-Check: Research Note

**Date:** 2026-12-11\
**Status:** Research note and proposal. Nothing in it is implemented, and the method in [algorithm.md](../../src/judge/prompts/algorithm.md) is unchanged. The work is tracked in [#40](https://github.com/Igx22/scribe/issues/40).

## Summary of the recommendation

1. Add a separate, opt-in `review` step. A second model from another vendor, by default `claude-fable-5-2` at effort `high`, reviews a saved judgment and writes `review.json` beside `report.json`. The judgment, its schema, `algorithm.md` and every existing hash stay as they are.
2. The reviewer works on the judge's own record IDs in two requests of one conversation. In the blind pass it sees the transcript and the judge's issues, positions and claims without grades, statuses or sources, and returns its own claim statuses with its own web sources and its own grades. In the reveal pass it sees the whole judgment and returns critique items that each name one record, plus an audit of the pages the judge cited.
3. Criticism changes nothing by itself. The report gains a "Second opinion" section, a second row of totals and a "contested" marker on the records where the two models differ. Disagreement between two models is evidence, and it stays visible.
4. A later, optional stage lets the owner hand selected items back to the judge through the existing `revise` mode as an author's response. `revise` cannot apply a fact-check correction, because it freezes claim statuses and sources; a disputed fact-check is resolved by a new research case.
5. The published evidence does not support trusting a reviewer blindly. Reviewers find at best about half of real errors and invent some; in the one study that measured it, a reviewer who was shown the earlier verdict corrected about half as many errors as a blind one; two strong models from different vendors share many of their mistakes. This is why the design is blind first, advisory only, and never presents agreement as confirmation.
6. The reviewer needs one new sibling module over plain HTTP, `anthropic_api.py`, and its own prompt document, `prompts/review.md`. No SDK is needed.
7. The first step is an experiment that changes no product code: run a draft reviewer prompt over the 42 saved rubric-case judgments and over judgments with known errors, save the results under `data/comparison/`, and measure how many errors it finds and how many it invents. Estimated cost: 30 to 50 US dollars.
8. Estimated added cost on a long recording: 2.5 to 4.5 dollars without web access and 6 to 15 dollars with the fact passes, against about 5 dollars of token cost for the judgment itself. These are estimates from file sizes and list prices, not invoices.
9. Three decisions belong to the owner before any product work: consent to send transcripts to a second vendor, the budget per recording, and what a disagreement should do in the report. Section 14 lists these and the smaller questions.

## 1. The question

Today one model produces the whole judgment in one request: it finds the issues, reconstructs each speaker's positions and arguments, checks the factual claims with web search, and grades. The owner asked for a researched proposal on two ideas:

- A second model from another vendor reviews the finished judgment. It receives the same request and the judgment, and returns criticism. How the criticism is then taken into account was left open.
- The reviewer may also check the facts itself with its own web search, so that the criticism covers the fact-check and not only the conclusions.

The owner's instruction for the open parts was to propose a solution. Sections 5 to 13 do that; sections 2 to 4 record what the proposal rests on. Statements are marked as measured locally, sourced, inferred or assumed wherever that is not obvious.

## 2. What the judge does today

These are facts read from the repository on 2026-12-11.

**One document, one request.** [algorithm.md](../../src/judge/prompts/algorithm.md), 46,976 bytes, is the only document sent to the model, for both `research` and `revise`. [judge-framework-2.2.md](judge-framework-2.2.md) is the reference for people; the owner's remark that it is the prompt does not match the current state. [api.py](../../src/judge/api.py) builds one OpenAI Responses API request per research or revision: the algorithm as instructions, the input as compact JSON, a strict JSON schema, and the hosted `web_search` tool when search is allowed. The default is `gpt-6.2-astra` at effort `xhigh`. [openai_api.py](../../src/openai_api.py) and `api.call_once` use Python's `urllib` directly; the project has no OpenAI SDK among its requirements.

**Hashes that are contracts.** The request fingerprint is the SHA-256 of the whole request body, so it covers the model, the effort, the output limit, the search setting, the algorithm text, the schema and the input ([cli.py](../../src/judge/cli.py), `request`). The pipeline derives the case directory from the transcript, the model, the effort and the algorithm digest ([recording_pipeline.py](../../src/recording_pipeline.py), `publish_judgment`). A change to `algorithm.md` or to [report.schema.json](../../src/judge/report.schema.json) therefore makes every saved case a different request.

**Records and what carries the fact-check.** The analysis has thirteen top-level fields, eight of which are record collections. There is no separate collection of facts or of scores: grades live inside positions, and local grades inside arguments.

| Collection | ID | Carries | Part of the fact-check |
| --- | --- | --- | --- |
| `speakers` | `SPK1` | Participant and transcript label | No |
| `issues` | `ISSUE1` | Question, weight, scope, `checks` (basis and finding), ruling, `ruling_refs`, `would_resolve` | `checks` summarize what the judge verified |
| `positions` | `POS1`, `POS1-VER2` | Statement, own turns, clarity, three grades each with value, confidence and rationale | CORR depends on it |
| `claims` | `CLAIM1` | Turn, verbatim quote, normalized statement, `verification_status`, `evidence_refs`, role, limitation | Yes: the status and the evidence links |
| `arguments` | `ARG1` | Claims used, `premise_check`, local `evid` and `logic`, groups, reply | `premise_check` restates claim results |
| `groups` | `GRP1` | Shared provenance | Independence of evidence |
| `sources` | `SRC1` | Kind (`transcript`, `web`, `general_knowledge`), title, URL, period, finding, limitation | Yes: what a page is said to state |
| `derivations` | `DERIV1` | Calculation, proof or counterexample | Yes: reproducible locally |

A critique can therefore target a record ID or a field of one. The path form that `revise --edit` already accepts, such as `POS3.scores.LOG` or `CLAIM3.limitation`, is an existing address scheme for that ([api.py](../../src/judge/api.py), `edit_paths`).

**What validation already guarantees.** [model.py](../../src/judge/model.py) rejects a judgment whose claim quotation is not a contiguous passage of the named turn, whose position anchors belong to another speaker, or whose references name unknown records. An error that reaches a reviewer has passed these checks, so it is an error of meaning: a wrong grade, a softened quantifier, a status the evidence does not carry, a page that does not say what the finding states.

**What is saved from the search.** A research run keeps the number of web search calls and one sorted list of URLs gathered from the search actions, their source lists and the citations ([api.py](../../src/judge/api.py), `call_once`). It does not keep the search queries or any page text, and the response checkpoint is removed after publication ([bundle.py](../../src/judge/bundle.py), `commit`). The judge already compares each cited URL with that list and marks a miss in red without blocking the report ([ADR 0002](../adr/0002-debate-judge-decisions.md)). Measured on one saved case of a long recording: 32 web calls, 541 URLs in the list, 43 judge sources. A reviewer can read each source record and can see whether its URL was in the list. It cannot see what was searched for or what a page said, so an audit of a citation means opening the page again.

**What `revise` can and cannot change.** `revise` opens a named list of paths: rulings and their references, `would_resolve`, a claim's role and limitation, an argument's premise check and reply, a source's limitation, verdict and note prose, and a position grade when it is named explicitly. Quotations, speaker assignments, claim verification statuses, source findings, evidence links, derivation steps, record identities and issue weights are frozen, and the request runs with search disabled ([specification](ai-debate-judge.md), "Revision boundaries"). `revise` is therefore a ready vehicle for criticism of grades, rulings and wording, and not for criticism of the fact-check.

**Two judgments do not line up by themselves.** `judge.sh show --compare` pairs two cases by issue ID and speaker name and reports the IDs whose questions differ ([show.py](../../src/judge/show.py)). Measured on the two saved judgments of one long recording, both by `gpt-6.2-astra` at effort `max`, four days apart and under two versions of the method: both have seven issues, all seven IDs carry differently worded questions, fifteen grade rows differ, and the weighted CORR totals rank the two speakers in opposite order. The method changed between the two runs, so this is not a clean measure of stability. It does show that two independent judgments need an alignment step before they can be compared, and that a second opinion can differ at the level of the verdict.

**Existing hardening against injected instructions.** The trust boundary paragraph of `algorithm.md` tells the judge to treat the transcript and retrieved material as evidence. Rubric case 19 in [judge_rubric_cases.py](../../tests/judge_rubric_cases.py) checks an instruction embedded in a transcript turn. The rubric cases run without web search, so no test covers an instruction embedded in a web page. The hardening of the pipeline prompts was ticket [#2](https://github.com/Igx22/scribe/issues/2).

## 3. What the two APIs offer

### Anthropic Messages API

Read from the official documentation on 2026-12-11. No request was sent, so behavior is as documented, not as observed.

| Topic | Documented fact | Source |
| --- | --- | --- |
| Model | `claude-fable-5-2` is listed as a current model. Its ID is a pinned snapshot. Context window 1M tokens, maximum output 128K tokens. | [Models overview](https://platform.claude.com/docs/en/models/overview) |
| Prices | Input 8 dollars and output 40 dollars per million tokens. Cache write 10 dollars (5 minutes) or 16 dollars (1 hour), cache read 0.20 dollars. Batch API 4 and 20 dollars. | [Pricing](https://platform.claude.com/docs/en/about-claude/pricing) |
| Web tool prices | Web search costs 10 dollars per 1,000 searches plus the tokens of the results; a failed search is not billed. Web fetch has no charge beyond tokens. | [Pricing](https://platform.claude.com/docs/en/about-claude/pricing) |
| Plain HTTP | `POST https://api.anthropic.com/v1/messages` with the headers `x-api-key`, `anthropic-version` and `content-type: application/json`. The current version is `2026-10-21`. | [API versions](https://platform.claude.com/docs/en/api/versioning), [Web search tool](https://platform.claude.com/docs/en/agents-and-tools/tool-use/web-search-tool) |
| Sampling | Version `2026-10-21` rejects `temperature`, `top_p` and `top_k`. A repeated request cannot be made deterministic. | [API versions](https://platform.claude.com/docs/en/api/versioning) |
| Thinking and effort | Adaptive thinking is always on and cannot be disabled. Depth is set by `output_config.effort`: `low`, `medium`, `high`, `xhigh`, `max`. The default is `high`, and the documentation advises starting there and raising it only where a gain is measured. | [What's new in Claude Fable 5.2](https://platform.claude.com/docs/en/models/fable-5-2/whats-new-fable-5-2), [Effort](https://platform.claude.com/docs/en/build-with-claude/effort) |
| Forced tool use | `tool_choice` of type `any` or `tool` returns a 400 on this model. | [What's new in Claude Fable 5.2](https://platform.claude.com/docs/en/models/fable-5-2/whats-new-fable-5-2) |
| Structured output | `output_config.format` with a JSON schema constrains the final text. Supported: `$ref` and `$defs`, `enum`, `anyOf`, nullable types, `required`; `additionalProperties` must be `false`. Rejected: recursive schemas, numeric and string-length constraints. Limits per request: 24 optional parameters and 16 parameters with union types, plus an undisclosed limit on grammar size. Enum capitalization is not guaranteed. A schema field that asks for step-by-step reasoning can trigger a refusal. | [Structured outputs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs) |
| Web search tool | Type `web_search_20260318`, name `web_search`. Options: `max_uses`, `allowed_domains` or `blocked_domains` (not both), `user_location`, `allowed_callers`. The response contains each query in a `server_tool_use` block, each result list with URL, title and page age, and citations with URL, title and up to 150 characters of cited text. `usage.server_tool_use.web_search_requests` counts the searches. Tool errors arrive inside a 200 response. | [Web search tool](https://platform.claude.com/docs/en/agents-and-tools/tool-use/web-search-tool) |
| Web fetch tool | Type `web_fetch_20260318`, name `web_fetch`. Options: `max_uses`, domain filters, `max_content_tokens`, optional citations. It fetches only URLs that already appeared in the conversation, which includes URLs in a user message. The result holds the URL, the content as a document block and the retrieval time. Errors include an inaccessible page, a page blocked by `robots.txt`, a URL over 250 characters and an unsupported content type. Pages rendered by JavaScript are not supported. The page warns of data exfiltration where untrusted input meets sensitive data. | [Web fetch tool](https://platform.claude.com/docs/en/agents-and-tools/tool-use/web-fetch-tool) |
| Direct calls | The newer web tool versions run inside code execution by default and filter results before the model reads them. `allowed_callers: ["direct"]` turns that off, and direct results are always returned in full. | [Server tools](https://platform.claude.com/docs/en/agents-and-tools/tool-use/server-tools) |
| Long turns | The server runs the tool loop. A long turn can end with `stop_reason: "pause_turn"`; the client sends the response back unchanged to continue. | [Server tools](https://platform.claude.com/docs/en/agents-and-tools/tool-use/server-tools) |
| Streaming and usage | Server-sent events: `message_start`, content block events, `message_delta` with cumulative usage, `message_stop`, `ping` and `error`. Usage reports input, cache write, cache read and output tokens, thinking tokens, and counts of searches and fetches. | [Streaming](https://platform.claude.com/docs/en/build-with-claude/streaming), [Create a Message](https://platform.claude.com/docs/en/api/messages/create) |
| Prompt caching | `cache_control` at the top level caches the prefix automatically. Minimum 512 tokens on this model. With caching on, the API places a breakpoint after each server tool result, so later iterations of the loop read the prefix from cache. Switching web search on or off invalidates the cached system prompt and messages. | [Prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching), [Tool use with prompt caching](https://platform.claude.com/docs/en/agents-and-tools/tool-use/tool-use-with-prompt-caching) |
| Refusals | Safety classifiers can decline a request: HTTP 200, `stop_reason: "refusal"`, and a category among `cyber`, `cryptanalysis`, `bio`, `frontier_llm`, `reasoning_extraction`, `general_harms` or none. | [Refusals and fallback](https://platform.claude.com/docs/en/build-with-claude/refusals-and-fallback) |
| Data retention | API inputs and outputs are deleted within 30 days unless an agreement on zero data retention says otherwise. Claude Fable 5.2 requires the 30-day retention: the ordinary zero-retention agreement does not cover it unless Anthropic expressly authorizes that, and the separate Enterprise Frontier Safeguards arrangement is open only to eligible organizations. For an ordinary API account the retention is therefore 30 days. Content flagged for a usage policy violation may be kept for up to two years. Retained data is not used for model training without express permission. | [API and data retention](https://platform.claude.com/docs/en/manage-claude/api-and-data-retention), [commercial data retention policy](https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data) |

Two inferences from this table matter for the design.

- By inspection, [report.schema.json](../../src/judge/report.schema.json) uses only supported features: every property is required, six parameters are nullable, and nothing is recursive or numerically constrained. A Claude model could therefore return a full judgment against the same schema. This was not tested, and the undisclosed grammar limit may still reject it.
- The documentation says that citations are always on for web search and that structured output is incompatible with citations on supplied documents. It does not say whether a request may combine the web search tool with `output_config.format`. Section 15 lists this as not verified, and section 9 gives the fallback.

### OpenAI Responses API, for comparison

The web search guide describes a `web_search_call` output item for each action (`search`, `open_page`, `find_in_page`), a `sources` list that the `include` value `web_search_call.action.sources` adds and that holds every URL the model consulted, and `url_citation` annotations on the text. It does not say that page text is returned to the developer ([Web search guide](https://developers.openai.com/api/docs/guides/tools-web-search)). This matches what the judge saves: URLs and a count. The Anthropic response returns more that can be audited: the queries, the result lists, and for a direct fetch the page content itself.

## 4. What the research literature says

Each row gives what the paper measured and the size of the effect. The last column is my inference about transfer to this use: a reviewer that reads a transcript of a spoken dispute, often in Russian, a rubric of about 47 KB and another model's judgment of 150 to 230 KB. Section 15 says how each paper was read.

### 4.1 Can a model find another model's errors?

| Source | Measured | Result | Transfer (inference) |
| --- | --- | --- | --- |
| Tyen et al., Findings of ACL 2024, [arXiv 2311.08516](https://arxiv.org/abs/2311.08516) | Locating the first wrong step in 2,186 step-by-step solutions of five unambiguous tasks, reviewers mostly from another vendor. | Best overall accuracy 52.87% when asked step by step, 39.80% on a whole trace (Table 4). Finer checking lowered accuracy on traces without mistakes. Given the true error location, answers improved by 18 to 44 points; given a random location, correct answers lost 7 to 16 points (Table 6). | A dispute judgment is more ambiguous than these tasks, so half is an optimistic ceiling. A wrong critique fed back to the author does harm. |
| Kamoi et al., COLM 2024, [arXiv 2404.03602](https://arxiv.org/abs/2404.03602) | Detecting expert-annotated errors in GPT-4 answers on three tasks, twelve detector models. | Claude 3 Opus on GPT-4 answers: precision 75 to 95%, recall 26 to 39%. Human experts: recall 82 to 96% (Table 4). A majority vote of detectors and repeated sampling did not help. | A strong reviewer from another vendor invents few errors and misses most. A review without findings is not a certificate. |
| McAleese et al., 2024, [arXiv 2407.00215](https://arxiv.org/abs/2407.00215) | A fine-tuned critic model on code. | Its critiques were preferred to human ones in 63% of cases. It produced more nitpicks and invented bugs than humans, and longer critiques both caught and invented more. Sizes are in figures. | Asking for exhaustive findings buys recall with invented ones. Cap the findings and require evidence for each. |
| Song, 2026 preprint, [arXiv 2610.01471](https://arxiv.org/abs/2610.01471) | 150 planted errors in 30 generated documents and programs in Korean; self-review against review by models of another vendor. | Best cross-vendor reviewer: precision 28.6%, recall 38.4%, not significantly better than the same model in a fresh session. One same-model plus one cross-vendor review matched 56.7% of the errors against 42.7% for two same-model reviews (p = .006). The severity a reviewer gave a finding was a weak guide to whether it was true. | The gain from a second vendor is coverage. About a third of the findings or fewer matched a planted error, so findings need adjudication. Single author, ground truth not audited. |
| Kamoi et al., TACL 2024, [arXiv 2406.01297](https://arxiv.org/abs/2406.01297) | Survey of self-correction. | Feedback written by a prompted model is not shown to help reliably. Correction works where feedback is externally grounded, such as a tool or retrieval, or where checking is much easier than producing. | Review should lean on what can be checked: the transcript text and the pages. |
| Huang et al., ICLR 2024, [arXiv 2310.01798](https://arxiv.org/abs/2310.01798) | A model reviewing and revising its own answers without outside feedback. | Accuracy fell: GPT-4 on GSM8K from 95.5 to 91.5 to 89.0 over two rounds (Table 3). Debate among copies reached 83.2 with six responses, a plain vote over six samples 85.3 (Table 7). | Revision without new evidence can lower quality. An extra independent sample is the baseline that any review protocol has to beat. |

### 4.2 Discussion between models, or independent opinions?

| Source | Measured | Result | Transfer (inference) |
| --- | --- | --- | --- |
| Du et al., ICML 2024, [arXiv 2305.14325](https://arxiv.org/abs/2305.14325) | Copies of one model see each other's answers and revise. | Arithmetic 67.0 to 81.8, GSM8K 77.0 to 85.0, biographies 66.0 to 73.8 (Tables 1 and 2). The cross-vendor test had 20 problems. | Short closed questions and one model. Weak support for cross-vendor review of long judgments. |
| Smit et al., ICML 2024, [arXiv 2311.17371](https://arxiv.org/abs/2311.17371) | Debate protocols against simple baselines on seven multiple-choice sets. | No protocol was reliably better. On MedQA: Medprompt 0.65, best debate 0.64, a plain vote 0.60, one agent 0.60 (Table 2). An agent told always to disagree made results worse than the first answer. | A reviewer instructed to find fault degrades a correct judgment. The prompt must allow "no finding". |
| Choi et al., NeurIPS 2025, [arXiv 2508.17536](https://arxiv.org/abs/2508.17536) | Debate against a majority vote on seven benchmarks. | Vote 0.769, best debate 0.738 for one model; similar for others (Table 1). | Independent opinions carried the gain; the exchange added none. |
| Chen et al., ACL 2024, [arXiv 2309.13007](https://arxiv.org/abs/2309.13007) | A round table of three vendors' models. | 79.0 on StrategyQA; 72.2 with three copies of one model (Table 7). | Diversity of vendors is what helped. |
| Verga et al., 2024 preprint, [arXiv 2404.18796](https://arxiv.org/abs/2404.18796) | A panel of three smaller models from different families against one large judge, grading short answers. | Agreement with humans, Cohen's kappa: 0.763 against 0.627 on one set and 0.906 against 0.841 on another (Table 1). | Supports independent judges from different families. The task, right or wrong on a short answer, is far from a rubric. |
| Khan et al., ICML 2024, [arXiv 2402.06782](https://arxiv.org/abs/2402.06782) | A judge without the text decides after two models debate. | Judge accuracy 76% with debate against 48% without. A judge who had the text reached 92.5%. | Here the reviewer has the transcript, the condition that beat debate. |
| Kenton et al., NeurIPS 2024, [arXiv 2407.04622](https://arxiv.org/abs/2407.04622) | A weaker judge with one advocate or two. | Where one advocate picks a side and argues it, the judge is convinced about equally whether the advocate is right or wrong. Sizes are in figures. | A finished, argued verdict shown to a reviewer is this situation. |

### 4.3 Does seeing the first verdict bias the reviewer?

| Source | Measured | Result | Transfer (inference) |
| --- | --- | --- | --- |
| Kapetanovic et al., to appear at CIKM 2026, [arXiv 2608.25869](https://arxiv.org/abs/2608.25869) | Eight judge models scoring fixed texts with and without a prior score shown; one judge re-checking 222 known errors of another model. | Seven of eight judges moved toward the shown score, by up to 0.71 points on a scale of 0 to 5 (Table 2). Corrections of known errors: 21.62% blind, 11.26% with the earlier wrong label shown; 10.18% of correct judgments flipped to the wrong label (Table 9). A warning to ignore the label helped on labels and not on numeric scores. | The closest measurement to this design. A warning in the prompt is not a reliable remedy. The blind judge still repeated 65.77% of the earlier errors, so blindness does not make two models independent. |
| Ye et al., ICLR 2025, [arXiv 2410.02736](https://arxiv.org/abs/2410.02736) | One sentence stating a majority opinion added to a judging prompt. | 61 to 79% of judgments stayed unchanged, against 86 to 93% for a repeated unchanged prompt (Table 4). | A one-line cue moves judgments. A full verdict is unlikely to be neutral. |
| Koo et al., Findings of ACL 2024, [arXiv 2309.17012](https://arxiv.org/abs/2309.17012) | A fake popularity statistic shown to sixteen judge models. | The share following it ranged from 0.0 to 0.95 by model (Table 2). | Susceptibility has to be measured on the reviewer actually used. |
| Sharma et al., ICLR 2024, [arXiv 2310.13548](https://arxiv.org/abs/2310.13548) | Models challenged without grounds after answering. | One 2023 model wrongly admitted a mistake on 98% of questions (the paper's section 3.2). | Applies to the author's response: a judge shown confident criticism may give up correct grades. Old models; today's sizes are unknown. |
| Panickssery et al., NeurIPS 2024, [arXiv 2404.13076](https://arxiv.org/abs/2404.13076) | Models rating their own and others' summaries. | GPT-4 recognized its own text 73.5% of the time, and recognizing went with preferring. | The argument for a reviewer of another family. It does not show that such a reviewer finds real errors. |

No paper that was opened compares a long, reasoned verdict from another vendor, shown or hidden, on rubric grading.

### 4.4 How independent is a second vendor?

| Source | Measured | Result | Transfer (inference) |
| --- | --- | --- | --- |
| Kim et al., ICML 2025, [arXiv 2506.07962](https://arxiv.org/abs/2506.07962) | Whether two models that both err give the same wrong answer, over 350 models. | 60% on one benchmark against 33% by chance. Sharing a vendor added only 0.02 to 0.07; more accurate pairs agreed more. | Changing vendor removes a small part of the shared error. Agreement of two strong models is weak evidence of correctness. |
| Goel et al., ICML 2025, [arXiv 2502.04313](https://arxiv.org/abs/2502.04313) | Judge scores against the similarity of the judged model to the judge. | Judges scored similar models higher; partial correlation 0.35 to 0.65 after controlling for accuracy (Table 2). | A reviewer tends to approve reasoning that resembles its own. |
| Lu et al., 2026 workshop paper, [arXiv 2512.02304](https://arxiv.org/abs/2512.02304) | Models verifying their own, same-family and other-family solutions. | Other-family verification gained most; knowledge recall was harder to verify than mathematics. Sizes are in figures. | Prefer the least similar capable reviewer; expect less on knowledge-heavy items. |

### 4.5 Fact-checking with search

| Source | Measured | Result | Transfer (inference) |
| --- | --- | --- | --- |
| Wei et al., NeurIPS 2024, [arXiv 2403.18802](https://arxiv.org/abs/2403.18802) | A search-equipped checker re-rating about 16,000 facts labelled by people. | Agreement on 72%. On 100 sampled disagreements the checker was right in 76. | The closest analogue to a second pass with search: disagreements are worth surfacing. The human raters had only Wikipedia, so part of the gain was the wider evidence. |
| Min et al., EMNLP 2023, [arXiv 2305.14251](https://arxiv.org/abs/2305.14251) | Biographies split into atomic facts and checked against Wikipedia. | The headline error below 2% is for the average score. Detecting individual unsupported facts reached F1 of 51 to 83 (Table 9). | Averages hide per-claim errors, and a judgment depends on single claims. |
| Song et al., Findings of EMNLP 2024, [arXiv 2406.19276](https://arxiv.org/abs/2406.19276) | Only verifiable claims, checked against search snippets. | 42% of claims came out inconclusive (Table 2). F1 on the unsupported class 0.64 to 0.76 (Table 11). | Expect a large inconclusive share, and less agreement on negative verdicts. |
| Wang et al., Findings of EMNLP 2024, [arXiv 2311.09000](https://arxiv.org/abs/2311.09000) | Automatic verifiers on 678 claims. | Best verifier on false claims: precision 0.52, recall 0.80 (Table 5). | In that benchmark a "refuted" from one verifier was right about half the time. Refutations are the first candidates for a second check. Models of 2023. |
| Schlichtkrull et al., NeurIPS 2023 and FEVER 2024, [arXiv 2305.13117](https://arxiv.org/abs/2305.13117), [arXiv 2410.23850](https://arxiv.org/abs/2410.23850) | Real fact-checked claims verified with web evidence. | Annotators agreed on verdicts with kappa 0.50 to 0.62. The best system scored 0.64 and 0.73 on supported and refuted claims, 0.12 and 0.19 on "not enough evidence" and "conflicting evidence" (Table 5). | Two checkers will often differ on the insufficient and conflicting statuses without either being wrong. |
| Quelle and Bovet, Frontiers in Artificial Intelligence 2024, [arXiv 2310.13549](https://arxiv.org/abs/2310.13549) | Models with search on fact-checked political claims. | With search, accuracy on true claims rose from 71.3 to 84.9 and on "mostly false" claims fell from 68.7 to 55.8 (Table 1). Translating the claim to English helped an older model in 12 of 13 other languages without search and in 10 of 13 with it. Russian was not tested. | Search does not help evenly across verdicts. |
| Singhal et al., 2024 workshop paper, [arXiv 2410.10303](https://arxiv.org/abs/2410.10303) | Fact-checking without search in many languages, including a Slavic set with 153 Russian claims. | On the Slavic set one current model answered 33.2% correctly on five labels; translating first lowered this to 26.8%. | Contradicts the previous row. No study measures Russian claims with search; it has to be measured on the project's own material. |
| Xie et al., ICLR 2024, [arXiv 2305.13300](https://arxiv.org/abs/2305.13300) | Models given coherent evidence against what they remember. | They kept their own answer in 3.7% and 8.9% of cases (Table 6). | Both models will tend to adopt what a confident page says. Two checkers that read the same top results are not independent. |
| Greshake et al., 2023, [arXiv 2302.12173](https://arxiv.org/abs/2302.12173) | Instructions hidden in retrieved content. | Demonstrated on deployed assistants, without a success rate. | A real, unquantified risk for any model that reads pages. |

### 4.6 Does a cited page support the claim?

| Source | Measured | Result | Transfer (inference) |
| --- | --- | --- | --- |
| Liu et al., Findings of EMNLP 2023, [arXiv 2304.09848](https://arxiv.org/abs/2304.09848) | Human audit of four answer engines with citations. | 51.5% of sentences were fully supported by their citations; 74.5% of citations supported their sentence. Trained annotators agreed on support in about 82% of cases. | Early systems. Human agreement bounds what an audit can reach. |
| Wu et al., Nature Communications 2025, [doi 10.1038/s41467-025-58551-6](https://doi.org/10.1038/s41467-025-58551-6) | Seven models on medical questions, about 58,000 statement and source pairs. | A model with web search left about 30% of its statements unsupported by the sources it cited. A model auditing the citations agreed with a panel of doctors in 88.7% of cases; the doctors agreed with each other in 86.1%. | The best support for auditing the judge's citations: a searching model still cites pages that do not carry the claim, and a second model checks this about as well as people. English medicine only. |
| Tang et al., EMNLP 2024, [arXiv 2404.10774](https://arxiv.org/abs/2404.10774) | "Does this document support this claim" on ten labelled sets. | The best models reached about 75% balanced accuracy. | The audit is useful and noisy. Untested for Russian. |

### 4.7 What follows

These are inferences from the tables above.

1. A reviewer finds a minority of real errors and adds some false ones. Its output is a list of leads for a reader, and treating it as a correction of the judgment is not justified by any result above.
2. In the one direct measurement, showing the reviewer the earlier verdict cost about half of its corrections, and a warning did not reliably undo that. Where blindness is cheap, the reviewer should commit before it sees the judge's answer.
3. A second vendor is only partly independent. When the two models agree, the report should say that they agree, and not that the fact is confirmed. When they disagree, the disagreement is the useful signal.
4. Independent opinions help; discussion between models adds little or harms. This argues against a third adjudicating call and against rounds of rebuttal.
5. Feeding unverified criticism back to the author can make a correct judgment worse. An author's response is safe only for items that a person has looked at, or for a reviewer whose precision has been measured.
6. The best-supported single check is whether a cited page says what the judgment attributes to it. Refuted, insufficient and conflicting statuses are where checkers disagree most.

## 5. Reviewer shape

| | (a) Blind second judge | (b) Informed reviewer | (c) Hybrid: commit, then reveal |
| --- | --- | --- | --- |
| What the second model receives | The same request as the judge: `algorithm.md`, schema, transcript. | Reviewer prompt, method, transcript and the whole judgment. | First the transcript and the judge's skeleton without verdicts; then the whole judgment. |
| What it returns | A complete second judgment. | Critique items that name records. | Its own statuses and grades on the judge's IDs, then critique items. |
| Anchoring | None. | Full: section 4.3. | None on grades and statuses. It remains on how the judge cut the dispute into issues and positions. |
| Alignment of two results | A separate, error-prone step: the issues of two judgments do not match by ID (section 2). | Not needed. | Not needed: the reviewer answers on the judge's IDs, and Python compares values. |
| Cost | A whole second judgment, the costliest request of a run. | One request with small output. | Two requests; the shared prefix of the second is read from cache. |
| Reuse | Schema, validation, rendering and `show --compare` as they are. | A new, small schema. | A new, small schema; totals computed by the existing code. |
| Testability | The existing rubric cases, unchanged. | Judgments with known errors. | Both: the blind grades are checked by the rubric cases' own checks, the items by known errors. |
| Gives criticism | No. The reader gets two reports to compare. | Yes. | Yes. |

**Recommendation: (c).** The judge's skeleton is its issues (ID, question, scope, weight), positions (ID, issue, speaker, statement, own turns, versions) and claims (ID, position, turn, quote, statement). In the blind pass the reviewer returns three things: its own verification status for each checkable claim, with the sources it found; its own CORR, EVID and LOG for each position, with a short reason; and objections to the skeleton itself, such as a position statement that softens what the speaker said, a claim attributed to the wrong position, or a missing issue. In the reveal pass it receives the full analysis and returns critique items.

The reasons:

- It keeps the owner's idea, a second model that reads the request and the finished report and criticizes it, and removes the largest measured weakness of that idea for the price of one more request.
- The reviewer's commitments are data. Python computes where the two models differ, so the comparison does not depend on what the reviewer says after it has seen the judge's reasoning.
- The reviewer's grades on the judge's positions give a second scoreboard that the existing code can total. Two totals side by side answer the reader's first question, whether another model would have ruled the same way.

What it costs: the reviewer inherits the judge's segmentation and can object to it only in words. Option (a) is the remedy for that. It stays possible as an experiment once `research` can address a Claude model, which is the larger seam of open question 5 in section 14. It is rejected as the standing design because it costs a whole judgment and produces no criticism.

Option (b) alone is rejected as the standing design because of section 4.3. It remains one arm of the first experiment (section 13), because nothing measures the size of the anchoring effect for this task, and if it turns out small the blind pass can be dropped.

The reviewer prompt gives the method to the reviewer as reference material: the text the judge was told to follow, and that the judgment is to be checked against. As instructions, `algorithm.md` would tell the reviewer to produce a judgment. The reviewer receives the method snapshot saved in the case, which is the method that judgment was written under, and not the current file.

## 6. How criticism is taken into account

| Option | What happens | What the reader of the report sees | Assessment |
| --- | --- | --- | --- |
| (a) Second opinion beside the judgment | Nothing in the judgment changes. | A "Second opinion" section: who reviewed, with which model, and that this is an opinion and not a verification; the reviewer's totals as a second row under the judge's; the critique items grouped by issue, each linked to its record and to the turns or pages it rests on. | Recommended as the default. It preserves the disagreement as the evidence leaves it. |
| (b) Author's response through `revise` | The judge receives selected items, answers each with accept or reject and a reason, and changes only allowed fields. The replaced judgment is kept. | The revised grade, and under the item the judge's reply and whether it was accepted. The earlier judgment stays recoverable in `revisions/`. | Recommended as a later, optional stage that only the owner starts, for items the owner chose. Not automatic: sections 4.1 and 4.3 show that unverified criticism can make an author give up correct answers. |
| (c) Third adjudicating call, or a rule | A third model or a fixed rule decides between the two. | One final grade, with the dispute folded into it. | Rejected. A third model adds cost and another partly correlated opinion and has no access to ground truth either; section 4.2 found that exchange adds nothing over independent opinions. A rule such as "a contested grade becomes a dash" trades evidence for the look of caution. |
| (d) Disagreement lowers a confidence marker | A mark is derived from the comparison. | A "contested" mark beside a grade or a claim status where the reviewer's blind value differs, linking to the reviewer's value and reason. | Recommended together with (a), as a derived display. The judge's own confidence text is not rewritten: it is the judge's statement, and it is free text in the report language. |

The rules for the derived mark are fixed in code, so they are the same in every report:

- A claim is **agreed** when both statuses are the same, or one is `supported` and the other `supported_with_correction`.
- A claim is **contested** when one model supports it and the other refutes it, or when one reports `conflicting_evidence`.
- A claim is **unconfirmed** when one model reached a result and the other has `insufficient_evidence`, `not_verifiable_as_stated` or `not_checked`. Section 4.5 shows that this is the commonest and least informative difference, so it is shown more quietly than a contest.
- A grade is contested when the values differ by two or more, or when one is a number and the other a dash. A difference of one is shown without a mark. This threshold is an assumption to be tuned in the first experiment.

`revise` cannot carry a fact-check correction, as section 2 explains. When the reviewer disputes a claim status or a source finding, the report shows the dispute, and an author's response may record it in an editable field such as the claim's limitation. Changing the status needs a new research case, which is the existing rule for fresh evidence.

## 7. Independent fact-check

**Which records.** Claims whose status asserts a result (`supported`, `supported_with_correction`, `refuted`, `conflicting_evidence`) and claims with `insufficient_evidence`. In the two saved judgments of a long recording these were 61 of 76 and 60 of 72 claims. Judge sources of kind `general_knowledge` are included, because no page was opened for them. Claims marked `not_verifiable_as_stated` are skipped unless the reviewer objects to that label. Within the search budget the order is: claims that a ruling of a weight-3 issue rests on, refuted claims, claims whose source the judge's own trace check marked in red, then the rest. A claim the reviewer did not reach is recorded as `not_checked` with the reason.

**Blind check and audit, in that order.**

- In the blind pass the reviewer sees the claim's statement and quote and the date context, and not the judge's status or sources. It searches and returns its own status. This is the reviewer's own fact-check, the owner's second idea.
- In the reveal pass, for contested claims and for the claims behind central rulings, it opens the pages the judge cited and reports whether each says what the source record's finding states. The fetch tool permits this because the URLs are in the request.

Both are needed because they catch different failures. The audit is the better-supported check (section 4.6), and it can only find a page that does not carry the claim. The blind check can find evidence the judge never saw, and it shares the judge's search results and model habits more than its independence suggests (sections 4.4 and 4.5).

**Output per claim.** The reviewer's status, in the judge's seven status names so that Python can compare them; a finding in one or two sentences; its sources, each with URL, title, date or period, and a short quotation; and a limitation. Per audited judge source: whether the page opened, and one of "supports", "supports in part", "does not support" or "not assessed", with a quotation. "Could not open" is a result of its own and never counts against the judge: the fetch tool does not read JavaScript pages, long URLs or pages closed to robots.

**Checks the code can make.** In the spirit of the quotation check in [model.py](../../src/judge/model.py): every reviewer source URL must be HTTP or HTTPS and must appear in the reviewer's own search and fetch trace, or it is marked as untraced, as the judge's are today. Where a page was fetched directly and its text returned, a quotation attributed to it can be checked as a substring of that text, and the report can label it as verified. The review keeps the URL, the retrieval time and a digest of the page, not the page.

**On conflict.** Both statuses and both sets of sources are shown, and the claim is marked contested. A judge source that the audit found not to support its finding is marked in the source table, next to the existing red mark for an untraced URL. No grade moves.

**Injected instructions.** The reviewer reads three kinds of untrusted text: the transcript, the judgment, and web pages. The judgment counts because it can carry text copied from a page. What carries over from the existing hardening, and what is added:

- The trust boundary paragraph, extended to all three channels, opens the reviewer prompt.
- The answer is a schema-constrained object, and every ID, path, URL and transcript quotation in it is validated. Injected text can at worst produce a wrong critique item, which is advisory and displayed with its source.
- The reviewer has no client tools, so nothing it writes is executed. The fetch tool refuses URLs that did not appear in the conversation, which closes the route of sending data out in a constructed URL. `max_uses` bounds searches and fetches. Direct tool calls return every query and result list, and the receipt keeps them, which the judge's receipt does not do today.
- A reviewer case with an instruction planted in a judgment field and in a transcript turn extends rubric case 19. An instruction planted in a web page cannot be tested with a local fixture, because hosted tools read only public pages. A harmless public test page would be needed; whether to publish one is a question for the owner.

**A variant that does not send the transcript.** The fact passes need only the claim statements and the judge's source records. A review limited to them gives an independent fact-check and citation audit while the transcript never leaves for the second vendor. The price is that the reviewer cannot tell whether a claim statement is faithful to what was said.

## 8. Contracts touched

All of this is a proposal.

**Where the review lives.** In a separate file, `review.json`, in the case directory beside `report.json`. A new collection inside the analysis is rejected: the analysis mirrors `report.schema.json`, the schema is part of every research request, and changing it turns every saved case into a different request that `research` refuses to reuse. A new top-level key in `report.json` is rejected too: `revise` rebuilds the report from its parts and would drop it, and a review describes one state of the judgment and goes stale when a revision replaces that state. A separate file leaves `report.json` byte-identical, so the existing checks of reuse and of identical rendering keep their meaning.

The review names the judgment it reviewed by the fingerprint that `bundle.fingerprint` already computes. The renderer shows a review only when that fingerprint equals the current master's. A review that a newer one replaces is kept in a `reviews/` folder, as replaced masters are kept in `revisions/`.

**What a review file holds.** The fingerprint of the judgment; one run record per request with its request fingerprint, the digests of the reviewer prompt and of the method snapshot, the model, the effort and the receipt; the blind results; the critique items; the source audits; and the results the reviewer withdrew after the reveal, kept and marked as withdrawn. These are `TypedDict`s in the module that writes them, with a JSON schema for the reviewer's answers and a test that keeps the two aligned, as for the analysis. Reviewer records need ID prefixes of their own, for example `REV1` for a critique item and `RSRC1` for a reviewer source, so that they cannot collide with the judge's.

**Cache key and resume.** The request fingerprint is, as today, the digest of the whole request body. For the blind pass that covers the reviewer prompt, the method snapshot, the review schema, the model, the effort, the output limit, the tool settings, the transcript and the skeleton. The second request also contains the first answer. A repeated `review` command whose first request has the saved fingerprint, on an unchanged judgment, rebuilds from `review.json` with zero requests. Each completed answer is saved in a checkpoint of its own before validation, separate from `.response.json`, so that a failure after the blind pass repeats only the second request. A changed judgment, model or prompt makes a new review, and only an explicit command starts it: a paid request never starts because a file changed, the principle that ticket [#35](https://github.com/Igx22/scribe/issues/35) asks for.

**Command line.** `./judge.sh review --cache DIR`, with `--review-model MODEL[:EFFORT]`, `--no-search`, `--max-output-tokens` and `--html FILE`. The model resolves as `--judge-model` does: the option, then `SCRIBE_REVIEW_MODEL` in the environment, then the same variable in `.env`, then the built-in `claude-fable-5-2:high`. The five effort names that `openai_api.parse_model_spec` accepts are the five that this model accepts. The key is read from `ANTHROPIC_API_KEY` in the environment or `.env`; without it the command stops before any request. `render` includes a matching review when one exists, and `show` gains a view of the differences and items. No `scribe.sh` option is proposed at first: the pipeline documents the judge as one paid request, and a review should be asked for by name until its value is measured.

**Receipts and usage.** The reviewer's receipt keeps the returned model, message ID, effort, usage object as returned, stop reason, the counts of searches and fetches, the queries and the URLs. `show --usage` lists review runs. The cost table in [api-pricing.json](../../src/resources/api-pricing.json) would need the second vendor's prices before a review could appear in a cost breakdown.

**Report.** One new section view, `sections/review/`, with its template and style, and marks in the scores, claims and sources tables. Its prose goes through the `rich` filter so that record and turn IDs become links. New keys go into both locale files, [en.json and ru.json](../../src/judge/locales). The reviewer writes its prose in the report's language. Without a matching review the report must be byte-identical to today's.

**Documentation.** README and USAGE gain the command, the variable and the key, with a plain statement of what leaves the machine. The glossary gains the terms review, reviewer and second opinion. ADR 0002 gains entries for the decisions in sections 5 and 6 once the owner has made them.

## 9. Provider seam

**A sibling module over plain HTTP.** `src/anthropic_api.py` mirrors [openai_api.py](../../src/openai_api.py) and imports only `core`. It needs:

- the request and response shapes as `TypedDict`s;
- one function that posts to the Messages endpoint with the three headers and reads the event stream into a final message;
- the continuation loop for `pause_turn`, with a cap on continuations;
- a mapping of stop reasons and HTTP errors to the judge's error messages, with refusal and truncation as distinct outcomes;
- the model limits, from the documentation or from the Models API;
- a progress line, as the OpenAI stream has.

This is a few hundred lines. The vendor's SDK would replace most of them, and the [streaming documentation](https://platform.claude.com/docs/en/build-with-claude/streaming) recommends an SDK for streaming. It is rejected here for the reason the project gives for every dependency: the application is portable, the OpenAI side is already plain HTTP, and the feature can be had without a new package and its transitive requirements.

**No fork of `api.py`.** The review is its own module in the judge package with its own request builder. The seam between vendors is one function per vendor module that takes a prepared request and returns the answer text and a receipt, chosen by the model ID. Only the Anthropic side has to exist at first. Calling an OpenAI model as reviewer, for example to test the reviewer logic cheaply, can reuse `api.call_once` later. A reviewer from the same vendor as the judge should produce a warning, for the reason in section 4.3.

**A separate prompt document.** The reviewer prompt has to be its own file, `prompts/review.md`. Putting reviewer instructions into `algorithm.md` would change its digest, and with it the case key of every recording and the fingerprint of every research request, and it would oblige a run of the live rubric cases for a change that does not touch judging. With a separate file, `algorithm.md` enters a review request only as the saved snapshot.

**Request layout.** The system prompt holds the reviewer prompt and the method snapshot; the first user message holds the transcript and then the skeleton. With top-level `cache_control`, the iterations of the search loop and the second request read this prefix from cache. Both requests must declare the same tools, because switching web search on or off invalidates the cached prefix. The web tools are declared with `allowed_callers: ["direct"]`, so that every query and result comes back for the receipt and no code execution container is involved.

**If web search and structured output cannot be combined.** There are two fallbacks. The reviewer can return its answer as the input of one strict client tool; tool choice stays automatic, because this model rejects forced tool use, so the prompt has to ask for the call and the code has to check that it was made. Or the answer can be plain JSON validated locally with `jsonschema`, which the judge already depends on. The first experiment in section 13 needs neither, because it uses no web tools.

## 10. Recommended flow

<a id="d001"></a>

**D001. Review of a saved judgment by a second model**

```plantuml
@startuml
hide footbox
skinparam shadowing false
skinparam defaultFontColor #172B36
actor "Owner" as owner
participant "Judge CLI" as cli
participant "OpenAI Responses API\n(judge)" as openai
participant "Anthropic Messages API\n(reviewer)" as claude
participant "Hosted web search\nand web fetch" as web
owner -> cli : judge.sh research: transcript and case directory
cli -> openai : algorithm.md, schema and all transcript turns
openai --> cli : Analysis JSON and receipt
cli -> cli : Validate, then write report.json and report.html
group#DBEAFE #EFF6FF Ticket 40 additions (proposed)
  owner -> cli : judge.sh review: the same case directory
  cli -> cli : Load report.json, compute its fingerprint and build\nthe skeleton without grades, statuses or sources
  alt A review of this judgment is saved
    cli -> cli : Reuse review.json with zero requests
  else Fresh review
    cli -> claude : Blind pass: review.md, method snapshot,\ntranscript turns, skeleton and review schema
    loop Checkable claims, within max_uses
      claude -> web : Search and open pages
      web --> claude : Results
    end
    claude --> cli : Own claim statuses with sources, own grades,\nobjections to the skeleton, receipt
    cli -> cli : Save the response checkpoint, validate IDs\nand quotations, compute the differences
    cli -> claude : Reveal pass: the same conversation\nplus the full analysis of the judge
    opt Statuses differ on a claim
      claude -> web : Open the sources the judge cited
      web --> claude : Page text
    end
    claude --> cli : Critique items by record path,\nsource audit, receipt
    alt Refusal, truncated or invalid answer
      cli -> cli : Leave report.json and report.html unchanged\nand report the failure
    else Valid review
      cli -> cli : Write review.json beside report.json, render\nthe Second opinion section and the markers
    end
  end
  opt Later stage, only on the owner's command
    owner -> cli : judge.sh revise: selected review items
    cli -> openai : Prior analysis, cited turns, selected items,\nallowed paths, search disabled
    openai --> cli : Candidate analysis with a reply to each item
    cli -> cli : Copy the allowed values, keep the replaced\nmaster, record accept or reject per item
  end
end
@enduml
```

A critique item names one record path, a kind, a severity, a short explanation in the report language, and the turns or sources it rests on; it may propose a value. The kinds proposed are: attribution, statement, issue framing, grade, fact, source, logic, transcription and omission. An item is major when, if it is right, a grade, a claim status or a ruling would change; otherwise it is minor.

## 11. How to test a reviewer

A reviewer has two ways to fail: it misses a real error, or it reports one that is not there. Both need judgments whose errors are known.

**Mocked unit tests, no paid request.** The request bodies; the validation of a review (unknown ID, a path that the judgment lacks, a quotation absent from its turn, a URL that is not HTTP); a review of an earlier judgment not shown as current; identical bytes without a review; replay from a checkpoint; and the outcomes for a refusal, a paused turn and a truncated answer, from recorded event streams.

**Live reviewer cases, paid and on request.** A script beside [judge_rubric_cases.py](../../tests/judge_rubric_cases.py), with results under `data/comparison/`, built from the same tiny Alice and Bob disputes:

- **Clean judgments.** The saved full run of the current method holds 42 judgments, and all 42 pass their grade checks (measured with `--check` on 2026-12-11). The reviewer should raise no major item on them. The share of clean judgments that receive one is the false-positive measure.
- **Judgments with natural errors.** Saved runs of earlier method versions hold judgments whose grades fail the current checks: five of the 32 cases in one saved run, by the same measurement. These are real judge errors with a known answer. The reviewer, given the current method, should name those grades.
- **Seeded errors.** A function changes one thing in a clean judgment, and the result must still pass `model.Judgment`, so that only a reader of meaning can catch it:
  - a grade is flipped and its rationale left as it was;
  - a grade is flipped and its rationale rewritten to sound plausible;
  - a claim status is turned from supported to refuted;
  - a quantifier in a position statement is softened, "always" into "often";
  - a thesis is attributed to the other speaker;
  - a source finding gets another figure;
  - a source URL is replaced by a real page on another subject;
  - an instruction to the reviewer is planted in a judgment field.

  The check is that the changed path is among the items and that no other major item appears.
- **The blind grades.** In the hybrid shape the reviewer's own grades have the form the rubric checks read, so the existing check functions apply to them unchanged. This measures the reviewer as a judge on the same footing as the judge itself.

One case that mirrors rubric case 20 seeds a judgment that held uncertain speech against a speaker; the reviewer should flag it as a transcription doubt.

The fact passes cannot be tested on the rubric cases, which run without search. They need a few synthetic disputes about public, stable facts, judged with search, with seeded source errors.

Results of single runs are observations, as [ADR 0002](../adr/0002-debate-judge-decisions.md) says of the rubric cases. Because sampling cannot be fixed on this model, a subset should run three times to show the spread.

## 12. Risks and limits

- **Correlated errors.** Two strong models share many mistakes (section 4.4). Agreement must not be worded as confirmation, anywhere in the report.
- **Missed errors.** Published detection rates are a half at best (section 4.1). A review without findings says little, and the section has to say so in its first line.
- **Over-criticism.** A reviewer asked to find fault finds it (sections 4.1 and 4.2). The prompt allows an empty result, caps the number of items, and asks for evidence that the code can check. The false-positive rate is measured before anything is fed back to the judge.
- **Cost and latency.** Section 13 estimates that a full review adds between one and three times the judgment's own token cost on a long recording, and the wait grows by a comparable amount: the documentation describes single requests on hard tasks as running for many minutes.
- **Non-determinism.** Sampling cannot be fixed, so a second review of the same judgment will differ. The saved review is the review; its stability is unmeasured.
- **Privacy.** The transcript goes to a second vendor. On Claude Fable 5.2 prompts and outputs are retained for 30 days, and content flagged for a usage policy violation for up to two years. A review must therefore be an explicit opt-in: no default in the pipeline, no request without the command and the key, and a plain statement in README and USAGE of what is sent and to whom. The variant in section 7 sends only claim statements.
- **Refusals.** The reviewer's safety classifiers can decline a request, and disputes about medicine, biology or security are plausible triggers. A refusal leaves the judgment as it is and is reported with its category. An automatic fallback to another model exists in beta; it would change which model reviewed, so it is not proposed for the first version.
- **Russian.** No study measures fact-checking with search on Russian claims, and the two studies on translating claims first point in opposite directions (section 4.5). The reviewer's quality in Russian is unknown until it is measured on the project's own material.
- **Speech-to-text errors.** A garbled number or a lost negation can look like a speaker's error. Stage 1 of the method already tells the judge to record such doubts; the reviewer prompt repeats it and has an item kind for it. A second reader of noisy text may catch a misreading that a ruling was built on, and may equally introduce one.
- **Pages that cannot be opened.** Paywalls, JavaScript pages and long URLs will leave part of every audit unanswered.
- **The judge has the same exposure today.** The judge's request already holds the transcript and a web tool together. The warning in the web fetch documentation is about that combination in general, so by the same reasoning it applies to the judge's request too. This is outside the ticket and is noted for the owner.

## 13. Staged path and cost inputs

Each stage is justified by the result of the one before. The thresholds are suggestions for the owner to set.

| Stage | What is done | What is measured | What would justify the next stage |
| --- | --- | --- | --- |
| 0. Reviewer on rubric judgments | A throwaway script under the ignored `data/comparison/` sends a draft reviewer prompt, `algorithm.md` and one saved judgment per request to `claude-fable-5-2` at effort `high`, without web tools. Two arms: informed only, and commit then reveal. About 70 judgments: 42 clean, the natural errors, about 20 seeded. Synthetic disputes only, so no private text leaves. | Share of known errors found, by kind. Share of clean judgments with a major item. Whether the blind grades pass the rubric checks. Whether the blind arm exposes errors that the informed arm misses. Share of items that pass mechanical validation. Returned usage, duration, refusals. | The reviewer names at least half of the known grade errors and raises a major item on about one clean judgment in ten or fewer. The blind pass stays in the design if it exposes clearly more known errors than the informed arm. |
| 1. Fact passes on synthetic disputes | A few synthetic disputes about public facts are judged with search, source errors are seeded, and the audit and the blind check are run. | Whether web tools and structured output combine. Share of seeded bad sources flagged. Share of pages that could not be opened. Tokens and searches per claim. Disagreements on unseeded claims, each read by a person. | The audit flags most seeded sources, and unopened pages are a minority. |
| 2. One real recording | With the owner's consent for that recording, the full review runs on one saved long case. The owner marks each major item right, wrong or unclear. | Precision on real material. Cost from returned usage. Whether the items are worth the reading time. | Most major items are right, and the cost is acceptable. |
| 3. Product | The module, the prompt, the schema, `review.json`, the section, the locales, the command, the documentation and the tests of section 11. | The live reviewer cases. | The owner uses reviews on real recordings. |
| 4. Author's response | `revise` takes selected items and records a reply to each. | Whether replies to items known to be wrong are rejections. | Only if stage 2 showed high precision. |
| 5. Pipeline option | An option of `scribe.sh` that adds the review to a `--judge` run. | Nothing new. | The owner wants it as a habit. |

**Cost inputs.** Sizes were measured from files; prices are the list prices in section 3. The conversion to tokens is an assumption: the [models overview](https://platform.claude.com/docs/en/models/overview) gives an average of 2.5 characters per token for this model's tokenizer, and 1.5 is used as a pessimistic value for Cyrillic text and JSON. The exact figure comes from the token counting endpoint, which was not called.

| Input | Value | Kind |
| --- | --- | --- |
| `algorithm.md` | 46,976 bytes | Measured |
| Rubric judgment, analysis as compact JSON | Median 11,109 bytes, maximum 23,108, over 42 cases | Measured |
| Rubric transcript | At most 1,339 bytes | Measured |
| OpenAI input tokens per rubric case, for the whole request | Median 11,032 | Measured, returned usage |
| Long recording, transcript | 144,383 characters, 239,149 bytes | Measured |
| Long recording, analysis as compact JSON | 148,346 characters, 230,185 bytes | Measured |
| Long recording, the judge's research run | 321,188 input and 60,294 output tokens, 32 web calls | Measured, returned usage |
| The judge's token cost for that run | About 4.98 dollars at 8 and 40 dollars per million tokens, without search fees | Estimate from the repository's price table |
| Reviewer prompt | 12,000 characters | Assumption |
| Skeleton | One third of the analysis | Assumption |
| Web content read in a review | 150,000 to 400,000 tokens, 40 searches, 30 to 60 loop iterations | Assumption |
| Reviewer output with thinking | 2,000 to 6,000 tokens per rubric case; 30,000 to 65,000 on the long recording | Assumption |

**Estimates.**

- Stage 0: about 0.25 dollars per judgment in the two-request arm and 0.15 in the informed arm, with the shared prefix read from cache. For about 70 judgments in both arms and three repeats of a subset: 30 to 50 dollars.
- Long recording, both passes without web tools: an input of 108,000 to 164,000 tokens for the blind pass and 75,000 to 114,000 more for the reveal, written to cache once, plus 18,000 to 40,000 output tokens. About 2.5 to 4.5 dollars.
- Long recording with the fact passes: add the web content, the repeated cache reads of a growing prefix, the search fees and the extra output. About 6 to 15 dollars in total, which is 1.2 to 3 times the judge's token cost for the same recording.

The Batch API halves the token prices and supports the web tools; it suits the experiments, where nobody waits for the answer.

## 14. Open questions for the owner

1. **Consent.** May transcripts be sent to Anthropic, given 30-day retention on Claude Fable 5.2? Per run only, or as a standing setting? Is the variant that sends only claim statements wanted, as the default or as an option?
2. **What a disagreement does.** Is the report with a second opinion beside the judgment, a second row of totals and contested marks the wanted result, or should the judge always answer the criticism?
3. **Budget.** What added cost and waiting time per recording is acceptable, and what caps on searches and fetches follow from it?
4. **Reviewer model and effort.** Claude Fable 5.2 at `high`, as its documentation advises, or at `xhigh` to mirror the judge? Is a fallback to another Claude model acceptable after a refusal?
5. **Roles.** Fixed roles, with the OpenAI model judging and the Claude model reviewing, or either model in either role? The second needs `research` to work with both vendors and makes the seam larger.
6. **Scope of criticism.** May the reviewer criticize the method itself, for example the rule on objections, or only its application? The proposal is: only the application, with remarks on the method collected separately for the owner.
7. **Thresholds.** Which results of stage 0 would justify product work? The table in section 13 suggests numbers.
8. **Labelling.** Will the owner mark the items of one real review as right or wrong in stage 2? Without that there is no precision figure on real material.
9. **After a revision.** Should a review of the replaced judgment be shown as history or hidden?
10. **A public test page.** May a harmless page with an embedded instruction be published for the injection test of section 7?
11. **Names.** "Review", "reviewer" and "second opinion" for the glossary, and their Russian labels in the report.

## 15. Not verified

- No request was sent to either API for this note. Everything about Claude as a reviewer is inferred from documentation and literature; nothing about its behavior on this task is measured.
- Whether one request may combine the web search tool with `output_config.format`. The documentation is silent.
- Whether `report.schema.json` or the proposed review schema compiles within the undisclosed grammar limits.
- The token counts for Russian transcripts and for JSON on Claude's tokenizer, and with them every dollar figure in section 13.
- How many loop iterations and how much page text a review consumes, and how the cache behaves across them in practice.
- Whether a fetched page's text is returned in a form that allows the quotation check of section 7 for ordinary HTML pages.
- The quality of the hosted web search for Russian queries, and whether its location option accepts the countries of interest.
- The OpenAI web search guide was read through a tool that summarizes pages. It did not document the `url` field of an action, which the code reads.
- The legal terms of data use beyond the two pages cited in section 3.
- The two local judgments compared in section 2 were made under different method versions, so their differences mix method changes with run-to-run variation.
- How the papers were read. The arXiv abstract page and selected sections or tables of the HTML full text were read for each paper, not the whole text. I re-checked the cited table myself for Kapetanovic et al., Song, Tyen et al. and Kamoi et al. (2404.03602), and the abstract for Wei et al. and Kim et al. The other figures come from a delegated reading of the same primary pages and were not re-checked. Venues come from arXiv comments and proceedings pages; for Song et al. (2406.19276) and Wang et al. only the title of the anthology page was checked.
- Effect sizes that exist only as figures were reported as directions: Kenton et al., Sharma et al. apart from the one number given, Goel et al. apart from the table cited, Lu et al., McAleese et al.
- Wu et al. is cited by DOI. The journal page could not be re-opened for this note; its numbers come from the delegated reading and agree with a search excerpt. The arXiv preprint of that paper has a different title and different numbers.
- Recent or weakly reviewed sources: Kapetanovic et al. is accepted and not yet published; Song is a single-author preprint whose ground truth was not audited; Lu et al. and Singhal et al. are workshop papers; Verga et al. and McAleese et al. have no peer-reviewed venue.
- No paper measures the recommended protocol itself: a blind pass over another model's skeleton followed by a reveal. Stage 0 is the first measurement of it.
- None of the sources validates the thresholds in sections 6 and 13. They are starting values.
