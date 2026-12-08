# RAG retrieval eval

Measures whether the Albert search returns the right document, and the right passage when the dataset has one, for each question of a dataset. Independent from the agent evals in `chat/evals/` (`make eval`).

| Dataset | Questions | Documents | Tests |
| --- | --- | --- | --- |
| `anssi` (default) | 196 | 10 ANSSI guides (PDF) | parsing + search |
| `service-public` | 300 | 3,572 Service-Public.fr pages (plain text) | search only |

## First run

Start with `service-public`: it needs no manual download and no OCR. Run the commands from the repository root.

1. In `env.d/development/common`, set:
   - `ALBERT_API_KEY`: your own key, as the collection is created in your Albert account.
   - `LLM_DEFAULT_MODEL_HRID`: a working model of your LLM configuration. It writes the search queries (not needed with `--no-rewrite`).
2. Install the dev dependencies (`pyarrow`):
   ```bash
   docker compose build app-dev
   ```
3. **`anssi` only**, before indexing:
   - Open the [GSNC guide](https://cyber.gouv.fr/documents/388/secnumcloud-referentiel-exigences-v3.2.pdf) in a browser (scripts get an HTML page), save it, then move it to the corpus folder, which does not exist yet on a fresh clone. The other guides are downloaded automatically.
     ```bash
     mkdir -p src/backend/chat/rag_evals/data/corpus
     mv <downloaded file> src/backend/chat/rag_evals/data/corpus/GSNC.pdf
     ```
   - In `env.d/development/common`, select the production parser and an OCR model of your LLM configuration:
     ```ini
     RAG_DOCUMENT_PARSER=chat.agent_rag.document_converter.parser.AdaptivePdfParser
     OCR_HRID=<model hrid>
     ```
4. Index the documents, once per dataset (long):
   ```bash
   make rag-eval-index RAG_EVAL_ARGS="--dataset service-public"
   make rag-eval-index RAG_EVAL_ARGS="--dataset anssi"
   ```
5. Run the eval, then make that run your baseline (baselines are local, none is committed):
   ```bash
   make rag-eval RAG_EVAL_ARGS="--dataset service-public --save --comment baseline"
   make rag-eval-baseline RAG_EVAL_ARGS="--dataset service-public"
   ```

## Try a variant

The run is compared with the dataset's baseline when there is one:

```bash
make rag-eval RAG_EVAL_ARGS="--dataset service-public --method hybrid --no-score-threshold --save --comment hybrid"
```

| Option | Default |
| --- | --- |
| `--method semantic\|lexical\|hybrid` | none sent, as in production (semantic) |
| `--score-threshold <x>` or `--no-score-threshold` | 0.6, as in production |
| `--limit <n>` | 20, to compute every k from one call |
| `--model <hrid>` or `--no-rewrite` | `LLM_DEFAULT_MODEL_HRID` |
| `--index-name <name>` | the dataset name |
| `--against <run id \| latest \| baseline:<name>>` | `baseline:<dataset>` |

To re-index (e.g. with another parser), delete `data/state/<dataset>.json`, or index under another `--index-name` and pass the same one to `make rag-eval`. The old Albert collection is not deleted. Guides already parsed with the same `RAG_DOCUMENT_PARSER` are reused from `data/parsed/<index>/`: delete that folder to parse them again, e.g. with another OCR model. Transient Albert errors are retried; after any other failure, the collection and the documents already stored are kept in `data/state/<index>.partial.json`, and indexing again resumes from there.

## Search queries

By default, the conversation agent writes the query, with the production RAG tool and instructions. `--no-rewrite` searches the raw questions, to measure the search alone.

- If the agent answers without searching, the search is forced and counted in `no_search`. Expect a higher rate than in production: the agent sees no attachment listing nor other tools.
- Queries are cached in `data/rewrites/<dataset>/<model>.json`, and redrawn when the model or a production prompt changes. Delete the file to force it.

## Summary coverage

`make rag-eval-coverage RAG_EVAL_ARGS="--documents 50 --runs 3"` measures the summary tool instead of the search. It sends 10 (default), 50, 100 or 380 synthetic documents to the production `summarize_documents()`, with a real LLM and no Albert search, and asks for the exact budget each one gives. It prints one line per run and saves nothing.

- **after_chunks**: documents whose exact budget is in their chunk summaries. A rounded budget ("9,46 M€") counts as lost.
- **named**: documents whose commune is in the final summary, whatever the budget.
- **in_summary**: documents whose exact budget is in the final summary.
- **attributed**: of those, the ones where the last commune named before the budget is the right one. "X euros for Y" wordings are missed.
- **error**: cause of a failed summary; the stages it did not reach show `-`.

Run 10 documents first to see the token count before a larger size.

## Answers

`make rag-eval-answers RAG_EVAL_ARGS="--questions 5"` runs the agent on a fixed sample of ANSSI questions (5 by default, 196 at most) with the production search tool on the `anssi` index, then asks the same questions to the agent without documents. The judge is `LLM_EVAL_JUDGE_MODEL_HRID`, as for `make eval`; use another model than the agent's. The agent sees the guides in the listing production adds for attached documents, all marked as available through tools only: none is inlined, even if it would fit. It has none of its other tools, `summarize` included. Columns count questions:

- **searched**: the agent called the search.
- **found**: a search returned a chunk of the gold guide.
- **correct**: the answer gives the key facts of the expected answer.
- **faithful**: every claim comes from the returned chunks, or for a follow-up from the previous answer. Answers without a search don't count.
- **memory_correct**: the answer without documents is correct, so the model already knew it.

`--extra` asks local questions instead, from `data/questions/anssi.json` (gitignored):

```json
{
  "no_answer": [{"id": "NOANS.1", "text": "A question the guides do not answer"}],
  "follow_up": [{"id": "FOLLOW.1", "previous": "GAUT.Q.21", "target": "GAUT.Q.22", "text": "Et leur complexité ?"}]
}
```

- **no_answer**: correct when the agent says the documents do not give the answer. It is not asked from memory, and never `found`.
- **follow_up**: `text` is asked after the ANSSI question `previous` and its expected answer, and judged on the expected answer of `target`, the ANSSI question it rephrases.

Each run is written to `data/answers/<model>/<date>.json`, with the answers, the search queries, the judge's reasons, the judge model and the commit: check the verdicts by hand before trusting the figures. A question that fails is printed with its error and left out of the figures; when all fail, nothing is written.

### Scoped and multi-document questions

`--dataset communes` asks 60 generated questions on the 50 look-alike documents of the summary coverage eval, each about one invented commune with one unique budget. Index them once with `make rag-eval-index RAG_EVAL_ARGS="--dataset communes"`, then run `make rag-eval-answers RAG_EVAL_ARGS="--dataset communes --questions 5"`. The values are invented, so there is no answer from memory, and each answer is checked against the budgets instead of judged. A number counts when it is within 1% of the budget, so "2,44 M€" passes for 2 437 512 €. Each type has its own checks:

- **scoped** (15): names one file (`contrat-007.md`) and not its commune, so only a search restricted to that file finds it. `right_document`: a search was restricted to it; `correct`: its budget is in the answer; `no_foreign`: no other document's budget is.
- **precise_fact** (10): names one commune, as a control. `found`: a search returned a chunk of its document; `correct`.
- **list** (25): asks the budgets of 2 or 3 communes. `all_found`: a search returned a chunk of each document; `all_attributed`: each budget follows the name of its commune.
- **derived** (10): asks a difference or a total of budgets. `result`: the number is right; `ingredients`: each budget it needs is in the returned chunks or the answer, to tell right data with bad maths from a lucky guess.

## Reading the results

Metrics are given for all questions and per question type, plus the p50 and p95 search latency:

- **hit@k**: share of questions with a chunk of the gold document in the first k chunks (chunks, not distinct documents). Production uses k=4; k=5 matches the ANSSI eval.
- **mrr**: mean of 1 / rank of the first gold chunk.
- **empty_rate**: share of questions with no result above the threshold (counted as misses).
- **no_search**: share of questions the agent answered without searching.
- **passage@k**: share of the gold passage found in the first k chunks (chunks of other documents don't count), averaged over the `n_passage` questions that have one. The gold passage is the expected answer's 5-word sequences found in the parsed guide (`data/parsed/<index>/`), so it does not depend on the chunking, but sequences cut by a chunk boundary count as missed. Sequences found more than once in the guide, e.g. a heading also in the table of contents, are left out. Answers with less than half of their sequences in the guide have no gold passage: they are paraphrased, or the parser lost the text. Service-Public has no expected answers, so it shows `-`.

Deltas are candidate minus reference. `*` marks p < 0.05 (paired permutation test; hit@4, hit@5, mrr and passage@4 on `all` only).

The comparison is refused when the question sets differ. It only warns when the query model, Albert models, collection, parser, indexing date or `--limit` changed: re-run the baseline before trusting the delta.

## Automated runs

The private repository `suitenumerique/conversations-eval` runs these commands on GitHub Actions, on demand and monthly, and keeps the data, index state, runs and baselines.

`RAG_EVAL_ROOT=<folder>` moves `data/`, `runs/` and `baselines/` to that folder. Docker does not mount it, so use it with a run on the host. Skip the system checks, the only part that needs a database:

```bash
cd src/backend
uv sync --locked --all-extras
set -a && . ../../env.d/test && set +a
export DJANGO_CONFIGURATION=Development RAG_EVAL_ROOT=<folder> \
  LLM_CONFIGURATION_FILE_PATH=<file> ALBERT_API_KEY=<key>
uv run python manage.py rag_eval_run --skip-checks --dataset anssi
```

## Dataset notes

Local files are all gitignored: `data/` (sources, parsed Markdown, index state), `runs/<dataset>/` and `baselines/<dataset>.json`. They are in `RAG_EVAL_ROOT` instead when it is set.

**`anssi`**, from [`betagouv/anssi-recommandations-cyber-data`](https://github.com/betagouv/anssi-recommandations-cyber-data):

- Pinned to `SOURCE_COMMIT` in `anssi.py`. The obsolete GHOM guide is dropped.
- **Do not commit the data**: the repository is Apache-2.0, but the questions CSV says "fourni à des fins de développement uniquement", and we have not confirmed with ANSSI whether that restricts reuse.
- The guide URLs of the CSV are dead; `anssi.py` maps them to the current ones. If a guide moves again, save it as `data/corpus/<REF>.pdf`: local files are used first.
- SHA-256 of the `GSNC.pdf` used for the baseline: `4d0f37a84f53321ffd210f7b85f02d79b6ff9df75b98aef4d9345109c5d9dbae`.

**`service-public`**, from [`AgentPublic/service-public`](https://huggingface.co/datasets/AgentPublic/service-public) (Licence Ouverte 2.0):

- Pinned to `SNAPSHOT` in `service_public.py` (about 200 MB, downloaded on first use).
- Each question is the title of its gold page and appears in no page body. Pages are indexed without their title, so the search must find the page that answers, not the matching title.
