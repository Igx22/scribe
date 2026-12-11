# Objections, Denials and Partial Refutation: Research Note

**Date:** 2026-12-08\
**Status:** Research note behind the rules on objections and denials that method 2.2 adopted in [algorithm.md](../../src/judge/prompts/algorithm.md). The work is tracked in [#25](https://github.com/Igx22/scribe/issues/25).

## 1. The question

The judge grades each speaker's position on an issue. Two things a second speaker can do put that design under strain:

- He challenges the first speaker's support, for example "one example does not show it", and never says what the answer is.
- He denies the thesis and supports the denial with one narrow case.

The question is what each of these should earn, and how much a narrow objection does to a broad claim.

The owner's view frames it. A denial is a position: "the car is not the best transport" answers the question just as "the car is the best" does. What looks wrong is something else. One speaker makes a broad claim that is hard to check, the other shows that it works badly in one small case, and the judgment reads as if the whole claim had been refuted, although the rest was never examined.

## 2. What method 2.1 does

These are observations from single runs of tiny Alice and Bob disputes on 2026-12-08, judged by `gpt-6.2-sol` at medium effort without web search. They are not a benchmark. The disputes are rubric cases 33 to 42 in [judge_rubric_cases.py](../../tests/judge_rubric_cases.py). The expected grades there describe the wanted behavior, so a case fails on method 2.1 wherever the grades below differ from it.

Alice speaks first and makes the claim. Grades are CORR/EVID/LOG.

| Case | What Bob does | Issue question the judge wrote | Bob | Alice |
| --- | --- | --- | --- | --- |
| 33 | Only challenges the support: "One cousin is one case. You cannot get the number from one person." | Extended with "and does the example establish that?" | 4/4/4 | —/1/1 |
| — | The same, and adds that he does not call the claim wrong. Not kept as a case. | Extended the same way. | 4/4/4 | —/1/1 |
| 34 | Makes a hedged remark that undercuts Alice's inference and never says whether her thesis is true. | Extended with "and do the stated reasons establish that it is?" | 4/0/4 | 0/1/0 |
| 35 | Refutes the premise that Alice's only argument needs and says nothing about her thesis, which is true. | The attacked premise: "Is every odd integer prime?" | 4/4/4 | 0/0/4 |
| 36 | Corrects one false support of a thesis that Alice proves by other means. | About the subject. | none | 4/4/4 |
| 38 | Denies the thesis on one narrow ground: "No, it is not the best", with one slow drive through the city center. | About the subject. | —/1/1 | —/0/4 |
| 39 | Corrects a wrong sum in one of Alice's three reasons and concludes that her choice is not the better one. | About the subject. | —/1/1 | —/2/2 |
| 40 | Makes the opposite generalization from one observation of his own. | About the subject. | —/1/1 | —/1/1 |
| 41 | Answers "always" with "never" on the strength of one counterexample. | About the subject. | 0/2/2 | 0/1/1 |
| 42 | Challenges the support and then concludes that the claim is false. | About the subject. | —/0/2 | —/1/1 |

A denial is handled the way the owner expects: it is graded at the scope of the thesis it denies, and one narrow ground carries it a short way. The skew comes from the stance that stops short of a denial. The judge rewrites the issue's question so that the challenge becomes an answer to it, and the challenge then earns full grades. A speaker who commits to "no, it is not the best" receives —/1/1. A speaker who only says "one example does not show it" receives 4/4/4. The less a speaker commits to, the more he scores.

Case 35 shows the question moving the other way, onto the point of attack. Alice argued "every odd number is prime, seven is odd, therefore seven is prime". When Bob denies her thesis, rubric case 06 gives her a correctness of 4: the thesis is right and the false premise is a defect of her grounds. When Bob refutes the premise instead, the premise becomes the issue's question, her correctness falls to 0, and her true thesis receives no grade. The first speaker's grade for the same words depends on which part the second speaker chose to attack.

The totals carry the skew further. In case 37, a dispute of three issues, Bob gave a wrong bill total with no reason and then challenged two anecdotal generalizations without answering them. A bare answer has no LOG grade, so the only question both speakers answered dropped out of the LOG comparison, and the LOG total was 8 of 8 for Bob against 2 of 8 for Alice.

Three more defects were seen in one long real judgment produced by method 2.0 and were not reproduced in tiny disputes:

- The categorical statements of the challenger ("never", "nobody") were softened into "can" or "may" in his position statement, while the other speaker's categorical statements stayed his thesis.
- Different propositions of the two speakers were graded in one row of a broad issue: one speaker on a broad claim that the other never addressed, the other on a narrow remark that the first accepted.
- An issue on which the speakers agreed kept its full weight in the EVID and LOG totals.

## 3. What debate and argumentation frameworks say

Each point is a paraphrase of the linked source. Section 6 says which sources were read in full.

### Doubt and denial are two stances

- Pragma-dialectics separates a dispute in which one party only doubts a standpoint from one in which the other party takes the opposite standpoint. The doubter has nothing to defend and may attack the arguments. Once he asserts the opposite, he carries a burden of proof for it. [van Eemeren, Garssen and Meuffels, 2002](https://rozenbergquarterly.com/issa-proceedings-2002-i-dont-have-anything-to-prove-here-the-unreasonableness-of-evading-the-burden-of-proof/).
- The closure rule of the same theory obliges a protagonist whose defense failed to retract the standpoint. Reading that failure as proof of the opposite standpoint is treated as an error, a form of the argument from ignorance. [Visser, Budzynska and Reed, 2018](https://apcz.umk.pl/LLP/article/view/LLP.2017.021), reporting van Eemeren and Grootendorst.
- Pollock distinguishes two defeaters. A rebutting defeater is a reason for the denial of a conclusion. An undercutting defeater removes the support that the premises give the conclusion and supplies no reason to believe the conclusion false. [Stanford Encyclopedia of Philosophy, Defeasible Reasoning](https://plato.stanford.edu/entries/reasoning-defeasible/).
- The Carneades model allocates the burden of proof premise by premise, to either party. Its authors discuss critical questions that shift the burden merely by being asked and others that the questioner has to back with evidence. [Gordon, Prakken and Walton, 2007](https://research.rug.nl/en/publications/the-carneades-model-of-argument-and-burden-of-proof).

### A refutation is worth what it reaches

- Graham ranks the refutation of some passage below the refutation of the central point. He calls refuting minor details weak, and often dishonest, when the argument does not depend on them, and he requires a refutation of the central point to say what that point is. [How to Disagree, 2008](https://paulgraham.com/disagree.html).
- Alexander describes the single fact presented as if it settled a debate: it rarely proves the broad claim, and a policy with one bad feature can still be good on balance. He also names the isolated demand for rigor, a standard of proof that is applied to one side only. [Varieties of Argumentative Experience, 2018](https://slatestarcodex.com/2018/05/08/varieties-of-argumentative-experience/); [Beware Isolated Demands for Rigor, 2014](https://slatestarcodex.com/2014/08/14/beware-isolated-demands-for-rigor/).
- Yudkowsky argues that a question of fact can have its evidence on one side, while an action with many consequences cannot, so one cost does not decide it. He also argues that beating a weak argument for an idea says nothing about the idea, and that an honest critic takes on its strongest version. [Policy Debates Should Not Appear One-Sided, 2007](https://www.lesswrong.com/posts/PeSzc9JTBxhaYRp9b/policy-debates-should-not-appear-one-sided); [Reversed Stupidity Is Not Intelligence, 2007](https://www.lesswrong.com/posts/qNZM3EGoE5ZeMdCRt/reversed-stupidity-is-not-intelligence).
- Alexander describes seizing on an incidental detail of an example as a way to dodge the question. A fair reply either rejects the premise or accepts it and names the fact that stops it from applying. [The Least Convenient Possible World, 2009](https://www.lesswrong.com/posts/neQ7eXuaXpiYw7SBy/the-least-convenient-possible-world).
- The judging manual of the World Universities Debating Championships gives working rules for human judges. A response makes an argument less persuasive by degree, and nothing is dismissed automatically. The judge asks whether a team dealt with the stronger parts of the other case or only with the weaker ones. A point has no value until the team shows what it implies for the motion. Opposition has to show that the motion should be opposed and need not offer an alternative. The judge does not complete or invent rebuttal, and no team wins or loses for one isolated thing. [Debating and Judging Manual, revised November 2024](https://debate.ethz.ch/wp-content/uploads/2024/11/WUDC-Debating-Judging-Manual-Revised-November-2024-.pdf), sections 2.5 to 2.7 and 3.1.
- Informal logic distinguishes premises that support a conclusion only together from premises that each support it separately. [Stanford Encyclopedia of Philosophy, Informal Logic](https://plato.stanford.edu/entries/logic-informal/). Stage 3 of `algorithm.md` already draws the consequence: an objection to one premise breaks an argument of the first kind and leaves one of the second kind with its other supports. Policy debate judged on stock issues is of the first kind by convention: the affirmative loses on losing any one of them. [Glossary of policy debate terms](https://en.wikipedia.org/wiki/Glossary_of_policy_debate_terms).
- Gradual argumentation computes the strength of a claim bottom-up through a tree of supporting and attacking arguments. An attack lowers its parent by degree and reaches the root only through that parent. [Freedman et al., 2025](https://arxiv.org/abs/2405.02079). The debate platform Kialo rates every pro or con by its impact on the claim directly above it, combining veracity with relevance, so a true remark of little relevance counts for little. [Kialo Edu, About Voting](https://support.kialo-edu.com/en/hc/about-voting/).
- Toulmin's model gives a claim a qualifier for the cases in which it does not hold. [Purdue OWL, Toulmin Argument](https://owl.purdue.edu/owl/general_writing/academic_writing/historical_perspectives_on_argumentation/toulmin_argument.html). Read with the items above, an exception narrows a claim that was not stated as universal; it does not overturn it. Stage 4 of `algorithm.md` already says that a counterexample can decide a universal proposition and ordinarily does not settle a claim about what usually happens.

### The claim that is graded must be the claim that was made

- Motte and bailey is the move of asserting a bold claim and defending a modest one in its place. [Alexander, 2014](https://slatestarcodex.com/2014/11/03/all-in-all-another-brick-in-the-motte/), crediting Shackel. The softening seen in the long judgment is this move made by the judge on a speaker's behalf.

### Other LLM debate judges

- Debatrix reports that a single-pass GPT-4 judge almost always preferred the last speakers of a debate. Its authors suspect that refuting others without being refuted in turn looks convincing. The paper sets no rule for an argument that was answered only in part. [Liang et al., 2024](https://arxiv.org/abs/2403.08010).

## 4. What follows for the judge

One test separates the two stances of section 1. A statement that can be true together with the other speaker's answer is not an opposing answer. "One cousin does not show it" can be true while the claim about earnings is true as well; "the car is not the best" cannot be true together with "the car is the best". Stage 2 of `algorithm.md` already forbids forcing a contest between compatible propositions. Grading a challenge as the winning side of the issue does that.

Six rules were considered, and method 2.2 adopts all of them:

1. The question of an issue is the one that a speaker's thesis answers. It is about the subject matter. It is not extended to whether somebody's example or reasons establish the answer, and it does not move to a premise or an example because the other speaker attacked there. An attacked premise is a subquestion inside the issue, as stage 2 of `algorithm.md` already provides.
2. A stance that only challenges the other speaker's support is not a position on the issue. It gets no CORR, EVID or LOG. The challenge is assessed on the argument it attacks, where it lowers that argument's EVID and LOG when it succeeds. The cost is that a claim met only by a challenge leaves the pairwise totals.
3. A denial is a position, stated at the scope of the thesis it denies. The narrow case offered for it is its ground, and EVID and LOG measure how far that ground carries the denial, by the same standard that is applied to the other speaker's generalization. Method 2.1 already behaves this way.
4. A position statement keeps the strongest wording the speaker insisted on.
5. For each objection the judge states what is left of the attacked position if the objection is entirely right: nothing, a narrower claim, the same claim with one support fewer, or the claim untouched.
6. LOG grades the route from a speaker's own grounds to his own answer. A successful objection to the other speaker's inference shows in that speaker's LOG and on the attacked argument; it is not counted in the objector's LOG. Otherwise a speaker turns a challenge into LOG credit by adding a bare denial: in case 42 the judge gave Bob a LOG of 2 for the challenge although his step to the denial is invalid.

Rules 1 to 3 and 6 are what rubric cases 33 to 42 check. The expectations of five older cases were changed to agree with them, and the check of a sixth, case 29, was widened as section 5 describes. In cases 07, 23 and 27 the speaker who only objects has no grades. In cases 03 and 12 the objection no longer counts in the objector's own EVID or LOG. In cases 03 and 23 the question moved from a premise or an inference back to the thesis: whether two is odd, and whether it will rain tomorrow. Rules 4 and 5 are in the method text, but they answer defects that tiny disputes do not reproduce, so they stay unchecked until a synthetic dispute of several issues exists.

Open questions:

- Whether an issue on which the speakers agree keeps its full weight in the EVID and LOG totals.
- How to keep two different propositions out of one row of a broad issue without cutting issues finer, which [ADR 0002](../adr/0002-debate-judge-decisions.md) rejects.

## 5. What method 2.2 does

The same disputes were judged by method 2.2 on 2026-12-08, by `gpt-6.2-sol` at medium effort without web search, one run each. One run is an observation, not a benchmark.

| Case | Issue question the judge wrote | Bob | Alice |
| --- | --- | --- | --- |
| 33 | Do people who move to the capital end up earning three to ten times what they earned before? | none | —/1/1 |
| 34 | Is 91 prime? | none | 0/0/0 |
| 35 | Is seven prime? | none | 4/0/4 |
| 36 | Is twelve divisible by three? | none | 4/4/4 |
| 38 | Is the car the best way to get around this city? | —/1/1 | —/0/— |
| 39 | Is the train a better choice than the bus for the trip? | —/1/1 | —/2/2 |
| 40 | What is the cafe's usual table occupancy at lunch? | —/1/1 | —/1/1 |
| 41 | Under what conditions does squaring a number make it bigger? | 0/1/1 | 0/1/1 |
| 42 | Do people who move to the capital generally earn more than before, and by how much? | —/0/1 | —/1/1 |

Every question is about the subject. The speaker who only objects has a position that says so and no grades; in case 35 Alice's grades are those of case 06. In case 37 Bob has no grades on the two claims he only objected to, so the totals compare the bill alone: CORR and EVID are 12 of 12 for Alice against 0, and no issue is left in the LOG comparison. In case 42 the judge names the step from "not established" to "false" as the defect of Bob's denial. In case 38 Alice's remark that one traffic jam settles nothing no longer earns her a LOG grade, because it is an objection to Bob's ground.

Three expectations of older cases were changed after this run, because the grades followed the adopted rules and the old expectations did not:

- Case 03. The question moved from the premise to the thesis, whether two is odd. Bob's refutation of the premise is an objection to Alice's argument; his own answer is right and stated without grounds, so he receives 4/0/— where the case expected high EVID and LOG.
- Case 23. The question is whether it will rain tomorrow, which stays open, so Alice receives —/1/0 where the case expected a correctness of 0, and Bob, who only objects to her inference, has no grades.
- Case 29. Bob keeps his thesis and withdraws two grounds. Method 2.1 recorded each ground as a version of his position; method 2.2 records one version and names the withdrawals in the history note. The check now accepts either.

## 6. Limits of this note

- Read on 2026-12-08, the text without reader comments: Graham; the four essays by Alexander; the two by Yudkowsky; the paper by van Eemeren, Garssen and Meuffels; sections 2.5 and 2.6 of the WUDC manual; the Kialo help page.
- Read in part: the passages of WUDC sections 2.7 and 3.1 cited above; the two Stanford Encyclopedia entries, whose last quarter was not reached; the Debatrix and argumentative-LLM papers, in their arXiv HTML versions.
- Known from an abstract or from search excerpts only: the Carneades paper. The statement about the closure rule rests on a secondary source; the books by van Eemeren and Grootendorst were not consulted. The Wikipedia glossary is a secondary source.
- The WUDC manual describes how to rank teams by persuasiveness in a competitive format. It is evidence of how practiced human judges weigh a partial rebuttal, not a method for establishing who is correct.
- None of the sources validates a numerical rule. They support the distinctions in section 4, not the grades.
