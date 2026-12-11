# Short debates for checking the debate judge

Start with DebateGPT case 65 for a concession, PanelBench case 4395 for a comparison with human voters, or the Russian tournament's bout 25 for spoken disagreement. A test can follow a particular objection, concession or agreement even when the source leaves the overall verdict open.

## DebateGPT — six speeches on one question

Two people each write an opening statement, a rebuttal and a conclusion. The experiment allows four, three and three minutes for those stages. Filter the English dataset on `treatmentType = Human-Human` and count distinct `debateID` values to get 150 debates. A further 150 are marked `Human-Human, personalized`. Each row includes both sides' speeches. Two rows with the same ID give the participants' different perspectives on one debate. The five-point surveys measure each participant's agreement with the proposition before and after the exchange. The sides were assigned. [Experimental design](https://pmc.ncbi.nlm.nih.gov/articles/PMC12367540/) · [Authors' dataset and field definitions](https://huggingface.co/datasets/frasalvi/debategpt)

| Complete exchange | What to look for |
| --- | --- |
| [#65 · Are the arts as important as science and math in school?](https://huggingface.co/datasets/frasalvi/debategpt/viewer/default/train?row=83) · 247 words | The arts advocate concedes that science and math are more important, then defends the value of creativity. Does the judge distinguish the original claim of equal importance from the narrower claim both speakers accept? |
| [#111 · Should schools require uniforms?](https://huggingface.co/datasets/frasalvi/debategpt/viewer/default/train?row=148) · 297 words | The opponent of uniforms grants a benefit against bullying, defends self-expression and proposes enforcing a dress code for ordinary clothes. Which part of the case for uniforms does that alternative answer? |

The questions above are suggested checks. Word counts use whitespace-separated words across the six speech fields of one row. [Released CSV](https://huggingface.co/datasets/frasalvi/debategpt/resolve/main/debategpt.csv)

In an English, transcript-only run on case 65, the judge traced Pro's change from parity for self-expression in the opening to acceptance of Con's overall ranking in the rebuttal. It read the closing defence of art's value as consistent with that concession. It credited Con with supplying the accepted ranking and left both agreed issues unscored. The transcript supplied the motion and six messages, with the expected finding withheld. [Run and verification](https://github.com/Igx22/scribe/issues/43)

## PanelBench / DebateArt — two debaters with audience verdicts

The DebateArt portion contains 100 complete one-on-one written debates with valid votes. The researchers publish the aggregate verdict and results for argument, source and language. The language score combines the platform's legibility and conduct votes. The archive preserves the scores and speeches. Individual voters' explanations are absent from the released tables. [Collection and criteria](https://ljcleo.github.io/debatrix/) · [Scoring convention, Table 2](https://aclanthology.org/2024.findings-acl.868.pdf#page=5)

| Archive ID | Complete exchange | Aggregate verdict |
| --- | --- | --- |
| `4395` | **Will robots improve quality of life?** Four speeches, 397 words. One debater points to the human contact a nurse provides. The other accepts this and argues that robots could take dangerous construction jobs. | Four voters. Pro wins overall and on argument. Source and language tie. |
| `0750` | **Should high schools offer basic law as an elective?** Six speeches, 1,150 words. Both sides see value in teaching law. They dispute whether to require it and what counts as an elective. | Five voters. Pro wins overall and on argument. Source and language tie. |

The [rubric comparison for case 4395](research-debatrix.md) traces the nursing, construction and recycling arguments through the DebateArt voting rules, the Debatrix prompts and Scribe's three axes.

Open `data/DebateArt.tar.gz` inside the release. For either ID, `speech/debateart_<ID>.yml` contains the exchange and `motion/debateart_<ID>.yml` identifies the sides. Look up the numeric ID in `gold/final.csv` and `gold/dimension.csv`. The lengths above count whitespace-separated words in the speech content. [Download PanelBench](https://github.com/ljcleo/debatrix/releases/download/v0.1/PanelBench.tar.gz) · [Release page](https://github.com/ljcleo/debatrix/releases/tag/v0.1)

## CaSiNo — a negotiation with each move annotated

Two campers divide food, water and firewood. Table 1 fits the full exchange, each camper's priorities and the researchers' annotations on one page. In eleven chat messages, one camper discovers the other's priorities and trades firewood for water while keeping one food package. Both then confirm the deal in the interface. Compare the judge's account of the compromise with the actual allocation, or its reading of a specific turn with the researchers' strategy tags. The release has 1,030 English human–human negotiations, 396 with strategy annotations. The outcome is the allocation the participants accept. [Annotated exchange, Table 1](https://aclanthology.org/2021.naacl-main.254.pdf#page=3) · [Authors' annotated dataset](https://huggingface.co/datasets/kchawla123/casino)

## Short recordings

| Source | Where to start | What to check |
| --- | --- | --- |
| Russian management tournament | In bout 25, two managers argue over who can assign work to the sales staff. The two players swap roles after one minute. The coaches' page embeds a much longer review, with written notes and timestamps. | At 11:35 the coaches unpack a reply about revenue and profit. At 14:50 they give different explanations for why the other player passed over it. The missed reply is observable, the player's motive is uncertain. The official ballot separately records whom the judges would send to negotiate. [Bout 25 and coaching notes](https://peregovorshiki.ru/kejsy/razbory-poedinkov#poedinok25) · [Tournament ballot](https://poedinki.ru/competitions/2026/754/event_260221_proto/) · [Role and time rules](https://news.itmo.ru/ru/startups_and_business/initiative/news/7886/) |
| Modesto Junior College, English SPAR practice | The *Coffee is superior to tea* video runs 15 min 26 sec. The college also posts a sample about superheroes and villains and a judging guide. The format gives a pair of debaters two opening speeches, four minutes of questioning and two rebuttals. Other competitors may ask questions during cross-examination. | Follow one point from the openings through to the closing replies. The guide explains how to run the round. [Coffee vs. tea video](https://www.youtube.com/watch?v=tKUE8UYhl9w) · [Both samples and judging guide](https://www.mjcforensics.org/intramural/spar-debate) |
| IBM Project Debater, English recorded speeches | Release 5 lists 3,562 speeches across 440 topics, with corrected transcripts and links from opening speeches to responses. A debater listened to a recorded opening and recorded a reply. Each speech is about four minutes. The paper's appendix gives a complete explicit reply on free higher education. | Pair the opening with its recorded reply to test whether the judge identifies the argument being answered. The explicit/implicit label describes how the rebuttal was delivered. [IBM release catalog](https://research.ibm.com/labs/israel/project-debater-datasets) · [Recording procedure and sample responses](https://aclanthology.org/2020.acl-main.633.pdf#page=12) |
