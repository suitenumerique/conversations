# RAG eval

Does the assistant find the right document, and answer correctly from it? This eval asks it questions whose answer is known, on documents attached as a user would attach them, and scores what it does. It runs the production agent, search tool and settings, so a run measures what users get.

It is separate from the agent evals in `chat/evals/` (`make eval`).

## How it works

For each question of a dataset:

1. The agent gets the question, with the dataset's documents attached.
2. It searches them with the production search tool (Albert), as often as it wants, then answers.
3. The eval scores its searches (did they return the right document, the right passage?) and its answer (graded by another LLM, or checked against known values).

A run prints the scores. A full run is also compared, question by question, with a **baseline**: an earlier run kept as the reference. That is how you see whether a change helps.

Only the code and the settings change what a run measures. To test a change (a new parser, another search method), run the eval on your branch or with other settings, and compare with the baseline.

## Datasets

| Dataset | Questions | Documents | Answer scored by | Shows |
| --- | --- | --- | --- | --- |
| `anssi` (default) | 214 | 10 ANSSI cybersecurity guides (PDF) | an LLM judge | 196 expert questions from ANSSI, also asked without documents to see what the model already knew; [18 of ours](#our-anssi-questions) on questions the guides don't answer and on follow-ups |
| `communes` | 60 | 50 invented documents, each giving one commune's budget | checks against the budgets, no judge | questions about one file, lists, totals |
| `service-public` | 300 | 3,572 Service-Public.fr pages | nothing (no expected answer) | search at scale: every request lists the 3,572 documents (about 200k tokens) |

## Run it on GitHub (nothing to install)

The private repository [`suitenumerique/conversations-eval`](https://github.com/suitenumerique/conversations-eval) runs the eval on GitHub Actions, with its own Albert key and the documents already indexed. It is the easiest way to run it:

```bash
gh workflow run rag-eval.yml -R suitenumerique/conversations-eval -f dataset=communes -f questions=5
```

The scores are in the job summary, the answers in the run's artifact. Its README lists the inputs (branch, settings) and how to change a baseline.

## Run it locally

Run the commands from the repository root. Start with `communes`: no download, no OCR, no judge.

1. In `env.d/development/common`, set:
   - `ALBERT_API_KEY`: your own key. The documents are indexed in your Albert account.
   - `LLM_DEFAULT_MODEL_HRID`: the model that answers.
   - `LLM_EVAL_JUDGE_MODEL_HRID`: another model, which grades the `anssi` answers.
2. Install the dev dependencies (`pyarrow`):
   ```bash
   docker compose build app-dev
   ```
3. Index the documents, once per dataset:
   ```bash
   make rag-eval-index RAG_EVAL_ARGS="--dataset communes"
   ```
4. Run 5 questions:
   ```bash
   make rag-eval RAG_EVAL_ARGS="--dataset communes --questions 5"
   ```
5. Open the answers file it prints (`data/answers/<model>/<date>.json`) and check a few verdicts by hand.

The other datasets:

- **`service-public`**: index it the same way; the 200 MB snapshot is downloaded on first use. Try `--questions 1` first, as each request is about 200k tokens.
- **`anssi`**, before indexing:
  - Open the [GSNC guide](https://cyber.gouv.fr/documents/388/secnumcloud-referentiel-exigences-v3.2.pdf) in a browser (scripts get an HTML page), save it, and move it to the corpus folder. The other guides are downloaded automatically.
    ```bash
    mkdir -p src/backend/chat/rag_evals/data/corpus
    mv <downloaded file> src/backend/chat/rag_evals/data/corpus/GSNC.pdf
    ```
  - In `env.d/development/common`, select the production parser and an OCR model of your LLM configuration:
    ```ini
    RAG_DOCUMENT_PARSER=chat.agent_rag.document_converter.parser.AdaptivePdfParser
    OCR_HRID=<model hrid>
    ```

## Test a change

1. Once, on `main`: run all the questions, save the run and make it the baseline. Baselines are local and gitignored.
   ```bash
   make rag-eval RAG_EVAL_ARGS="--dataset anssi --save --comment baseline"
   make rag-eval-baseline RAG_EVAL_ARGS="--dataset anssi"
   ```
2. Make the change, then run all the questions again:
   ```bash
   make rag-eval RAG_EVAL_ARGS="--dataset anssi"
   ```
   It prints the delta with the baseline; `*` marks a significant one.

What to change:

- **Search settings**, in `env.d/development/common`: `RAG_SEARCH_METHOD` (`semantic`, `lexical` or `hybrid`), `RAG_SEARCH_SCORE_THRESHOLD` (empty for none, which `lexical` and `hybrid` need) and `RAG_SEARCH_RESULTS_COUNT`.
- **The model that answers**: `LLM_DEFAULT_MODEL_HRID`.
- **Code** (prompt, tools, search): check out your branch.
- **Parser or chunking**: the documents must be indexed again. Index under a new name, and run on it:
  ```bash
  make rag-eval-index RAG_EVAL_ARGS="--dataset anssi --index-name anssi-v2"
  make rag-eval RAG_EVAL_ARGS="--dataset anssi --index-name anssi-v2"
  ```

On GitHub, the workflow takes the same changes as inputs: see [Run it on GitHub](#run-it-on-github-nothing-to-install).

The agent writes new search queries on every run, so two runs of the same code differ a little: trust only significant deltas. A sample (`--questions`) is never compared. The comparison warns when a setting, the Albert models, the collection or the parser changed: when that is not what you test, re-run the baseline first.

## Read the results

Start with these:

| Metric | Question it answers |
| --- | --- |
| `found` | Did any search return a chunk of the right document? |
| `hit@4` | Was it in the 4 chunks of the agent's first search? |
| `correct` | Does the answer give the expected key facts? |
| `memory_correct` | Is the answer without documents correct too? If it is as high as `correct`, the documents add nothing. |
| `no_search` | How often did the agent answer without searching? |

The answers file has every answer, search query and judge's reason: read some before trusting the figures. All the metrics are defined in [Metrics](#metrics).

## Reference

### Options

| Option | Default |
| --- | --- |
| `--dataset anssi\|service-public\|communes` | `anssi` |
| `--questions <n>` | all; a sample is not compared with a baseline |
| `--index-name <name>` | the dataset name |
| `--save` and `--comment <text>` | not saved |
| `--against <run id \| latest \| baseline:<name>>` | `baseline:<dataset>` |

`make rag-eval-baseline` takes `--dataset`, and `--run <run id>` to pick another run than the latest.

### What a run does exactly

- The documents are listed in the system prompt as production lists attachments, all marked as available through tools only: none is inlined, even if it would fit. Service-Public pages are listed by id, as their title is the question.
- The agent has the production search tool and none of its other tools, `summarize` included.
- Ranks (`hit@k`, `mrr`) are those of its first search; `found` looks at all of them. An answer without a search counts as a miss.
- `anssi`: the judge (`LLM_EVAL_JUDGE_MODEL_HRID`, as for `make eval`) grades the answer, and the agent without documents answers the same question.
- Each run writes `data/answers/<model>/<date>.json`: the answers, the search queries and refs, the judge's reasons, the models and the commit.
- A question that fails is printed with its error. The run is then not saved, as it would not compare with its baseline, and the command fails: run it again.

Limits of measuring production as it is:

- A run costs one agent run per question, plus a run without documents and up to 3 judge calls for `anssi`.
- Ranks stop at what production returns: with 4 chunks per search, a right chunk at rank 6 of Albert's results is a miss.

### Metrics

Each metric is a mean over all questions, and per question type. The latency (p50, p95) is that of a whole agent run, what the user waits for.

- **hit@k**: share of questions with a chunk of the right document in the first k chunks of the first search (chunks, not distinct documents).
- **found**: share of questions where any search returned a chunk of the right document.
- **mrr**: mean of 1 / rank of the first right chunk in the first search.
- **empty_rate**: share of questions with no chunk at all (counted as misses).
- **no_search**: share of questions answered without a search.
- **passage@k** and **passage_found**: share of the expected passage found in the first k chunks of the first search, or in any chunk, over the `n_passage` questions that have one. The expected passage is the expected answer's 5-word sequences found in the parsed guide (`data/parsed/<index>/`), so it does not depend on the chunking. Sequences cut by a chunk boundary count as missed, and those found more than once in the guide (e.g. a heading also in the table of contents) are left out. Answers with less than half of their sequences in the guide have no passage: they are paraphrased, or the parser lost the text.
- **correct**: the answer gives the key facts of the expected answer.
- **faithful**: every claim comes from the returned chunks (or, for a follow-up, the previous answer). Answers without a search don't count. The judge is strict: general knowledge added to a right answer fails it.
- **memory_correct**: the answer without documents is correct.
- the [`communes` checks](#communes-checks).

Deltas are candidate minus reference. `*` marks p < 0.05 (paired permutation test; `hit@4`, `mrr`, `found`, `passage@4` and `correct`, on `all` only).

### `communes` checks

The 60 questions are generated from the 50 documents of the [summary coverage eval](#summary-coverage), each about one invented commune with one unique budget. The values are invented, so there is no answer without documents, and each answer is checked against the budgets. A number counts when it is within 1% of the budget, so "2,44 M€" passes for 2 437 512 €. These checks cover retrieval, so `communes` has no ranks.

- **scoped** (15): names one file (`contrat-007.md`) and not its commune, so only a search restricted to that file finds it. `right_document`: a search was restricted to it; `correct`: its budget is in the answer; `no_foreign`: no other document's budget is.
- **precise_fact** (10): names one commune, as a control. `found` and `correct`.
- **list** (25): asks the budgets of 2 or 3 communes. `all_found`: a search returned a chunk of each document; `all_attributed`: each budget follows the name of its commune.
- **derived** (10): asks a difference or a total. `result`: the number is right; `ingredients`: each budget it needs is in the returned chunks or the answer, to tell right data with bad maths from a lucky guess.

### Our `anssi` questions

ANSSI's questions all have an answer in the guides, and are asked alone. `anssi_extra_questions.json` adds ours, asked in the same run, which test two other behaviours:

- **no_answer** (9): a question the guides don't answer. Correct when the agent says the documents do not give the answer. It is not asked without documents, and has no right document, so no retrieval scores.
- **follow_up** (9): asked after an ANSSI question (`previous`) and its expected answer, it only makes sense in that conversation ("Et leur complexité ?"). It is judged on the expected answer of `target`, the ANSSI question it rephrases.

### Summary coverage

`make rag-eval-coverage RAG_EVAL_ARGS="--documents 50 --runs 3"` measures the summary tool instead of the search. It sends 10 (default), 50, 100 or 380 synthetic documents to the production `summarize_documents()`, with a real LLM and no Albert search, and asks for the exact budget each one gives. It prints one line per run and saves nothing. Run 10 documents first to see the token count.

- **after_chunks**: documents whose exact budget is in their chunk summaries. A rounded budget ("9,46 M€") counts as lost.
- **named**: documents whose commune is in the final summary, whatever the budget.
- **in_summary**: documents whose exact budget is in the final summary.
- **attributed**: of those, the ones where the last commune named before the budget is the right one. "X euros for Y" wordings are missed.
- **error**: cause of a failed summary; the stages it did not reach show `-`.

### Re-index

Delete `data/state/<dataset>.json`, or index under another `--index-name` and pass the same one to `make rag-eval`. The old Albert collection is not deleted. Guides already parsed with the same `RAG_DOCUMENT_PARSER` are reused from `data/parsed/<index>/`: delete that folder to parse them again, e.g. with another OCR model. Transient Albert errors are retried; after any other failure, the documents already stored are kept in `data/state/<index>.partial.json`, and indexing again resumes from there.

### Run outside Docker

`RAG_EVAL_ROOT=<folder>` moves `data/`, `runs/` and `baselines/` to that folder; this is how `conversations-eval` keeps them. Docker does not mount it, so use it with a run on the host, skipping the system checks, the only part that needs a database:

```bash
cd src/backend
uv sync --locked --all-extras
set -a && . ../../env.d/test && set +a
export DJANGO_CONFIGURATION=Development RAG_EVAL_ROOT=<folder> \
  LLM_CONFIGURATION_FILE_PATH=<file> ALBERT_API_KEY=<key>
uv run python manage.py rag_eval_run --skip-checks --dataset anssi
```

### Dataset notes

Local files are all gitignored: `data/` (sources, parsed Markdown, index state, answers), `runs/<dataset>/` and `baselines/<dataset>.json`.

**`anssi`**, from [`betagouv/anssi-recommandations-cyber-data`](https://github.com/betagouv/anssi-recommandations-cyber-data):

- Pinned to `SOURCE_COMMIT` in `anssi.py`. The obsolete GHOM guide is dropped.
- **Do not commit the data**: the repository is Apache-2.0, but the questions CSV says "fourni à des fins de développement uniquement", and we have not confirmed with ANSSI whether that restricts reuse.
- The guide URLs of the CSV are dead; `anssi.py` maps them to the current ones. If a guide moves again, save it as `data/corpus/<REF>.pdf`: local files are used first.
- SHA-256 of the `GSNC.pdf` used for the baseline: `4d0f37a84f53321ffd210f7b85f02d79b6ff9df75b98aef4d9345109c5d9dbae`.

**`service-public`**, from [`AgentPublic/service-public`](https://huggingface.co/datasets/AgentPublic/service-public) (Licence Ouverte 2.0):

- Pinned to `SNAPSHOT` in `service_public.py` (about 200 MB, downloaded on first use).
- Each question is the title of its page and appears in no page body. Pages are indexed without their title, so the search must find the page that answers, not the matching title.
