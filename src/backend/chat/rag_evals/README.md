# RAG eval

Does the assistant find the right document, and answer correctly from it? This eval asks it questions whose answer is known, on documents attached as a user would attach them, and scores what it does. It runs the production agent, search tool, parser and settings, so a run measures what users get.

It runs on any dataset: a folder of documents and questions. A small example ships with the code, so you can run it right away. It is separate from the agent evals in `chat/evals/` (`make eval`).

## How it works

1. `make rag-eval-index` parses the dataset's documents with the production parser and stores them in an Albert collection, once.
2. `make rag-eval` asks each question to the agent, with the documents attached. It searches them with the production search tool, as often as it wants, then answers.
3. The eval scores its searches (did they return the right document?) and its answer (graded by another LLM).

Only the code and the settings change what a run measures. To test a change (a new parser, another search method), run the eval on your branch or with other settings.

## Run the example

From the repository root:

1. In `env.d/development/common`, set:
   - `ALBERT_API_KEY`: your own key. The documents are indexed in your Albert account.
   - `LLM_DEFAULT_MODEL_HRID`: the model that answers.
   - `LLM_EVAL_JUDGE_MODEL_HRID`: another model, which grades the answers.
2. Index the example, once:
   ```bash
   make rag-eval-index
   ```
3. Run it:
   ```bash
   make rag-eval
   ```
4. Open the answers file in `src/backend/chat/rag_evals/example/output/answers/` (the path printed is the one inside Docker) and check a few verdicts by hand.

## Run your own dataset

Make a folder:

```
my-dataset/
  dataset.json      {"format_version": 1, "name": "my-dataset"}
  documents/        your documents: PDF, Markdown, Word, ODT...
  questions.jsonl   one question per line
```

Each line of `questions.jsonl` is a JSON object:

```json
{"id": "b3-prix", "question": "Combien coûte le bulletin n°3 ?", "document": "casier-judiciaire-bulletin-3.md", "expected_answer": "Il est gratuit."}
```

| Field | Required | Used for |
| --- | --- | --- |
| `id` | yes | a unique id |
| `question` | yes | what the agent is asked |
| `document` | no | the file in `documents/` that answers it: retrieval scores |
| `expected_answer` | no | the key facts of a right answer: the `correct` and `memory_correct` verdicts |
| `type` | no | a row of scores per type (any name but `all`) |

All fields are strings. Each score uses only the questions that have its fields. Unknown fields are ignored with a warning. The dataset `name` (default: the folder's name) and `--index-name` are plain file names, without `/`. Documents no question points to are indexed too: they make the search harder, as in a real conversation. See [`example/`](example/) for a complete dataset.

Then pass its path (absolute, or relative to the repository root); `make` mounts it in Docker as `/rag-eval-dataset`, so the paths printed under `/rag-eval-dataset/` are in your folder:

```bash
make rag-eval-index RAG_EVAL_DATASET=~/my-dataset
make rag-eval RAG_EVAL_DATASET=~/my-dataset RAG_EVAL_ARGS="--questions 5"
```

Our team's datasets live in the private repository `suitenumerique/conversations-eval`, which runs them on GitHub Actions.

## Test a change

Run all the questions and save the run, once on `main` and once with the change:

```bash
make rag-eval RAG_EVAL_DATASET=<dataset> RAG_EVAL_ARGS="--save --comment main"
```

What to change:

- **Search settings**, in `env.d/development/common`: `RAG_SEARCH_METHOD` (`semantic` when empty, `lexical` or `hybrid`), `RAG_SEARCH_SCORE_THRESHOLD` (`0` for none; only sent for semantic search) and `RAG_SEARCH_RESULTS_COUNT`.
- **The model that answers**: `LLM_DEFAULT_MODEL_HRID`.
- **Code** (prompt, tools, search): check out your branch.
- **Parser or chunking**: the documents must be indexed again. Index under a new name, and run on it:
  ```bash
  make rag-eval-index RAG_EVAL_DATASET=<dataset> RAG_EVAL_ARGS="--index-name v2"
  make rag-eval RAG_EVAL_DATASET=<dataset> RAG_EVAL_ARGS="--index-name v2"
  ```

The agent writes new search queries on every run, so two runs of the same code differ a little: don't trust a small difference.

## Read the results

Start with these:

| Metric | Question it answers |
| --- | --- |
| `found` | Did any search return a chunk of the right document? |
| `hit@4` | Was it in the 4 chunks of the agent's first search? |
| `correct` | Does the answer give the expected key facts? |
| `memory_correct` | Is the answer without documents correct too? If it is close to `correct`, compare the answers question by question: the model may already know the dataset. |
| `no_search` | How often did the agent answer without searching? |

The answers file has every answer, search query and judge's reason: read some before trusting the figures.

## Reference

### Options

Both commands take `--dataset <folder>` (`make` sets it from `RAG_EVAL_DATASET`; default: the example) and `--index-name <name>` (default: the dataset's name). `make rag-eval` also takes:

| Option | Default |
| --- | --- |
| `--questions <n>` | all (a fixed sample) |
| `--save` and `--comment <text>` | not saved |

### What a run does exactly

- The documents are listed in the system prompt as production lists attachments, under their file names, all marked as available through tools only: none is inlined, even if it would fit.
- The agent has the production search tool and no other tool: not `summarize`, nor the tools of its model configuration (`tools` in the LLM configuration). The answer from memory has no tool at all.
- Ranks (`hit@k`, `mrr`) are those of its first search; `found` looks at all of them. An answer without a search counts as a miss.
- The judge (`LLM_EVAL_JUDGE_MODEL_HRID`, as for `make eval`) grades the answers. For a question with an expected answer, the agent without documents answers it too.
- A document added, removed or changed since indexing fails the run before any paid call: index the dataset again.
- A question that fails is printed with its error. The run is then not saved, as its scores would not be those of the whole dataset, and the command fails: run it again.

Limits of measuring production as it is:

- A run costs, per question, one agent run, plus one run without documents and up to 3 judge calls.
- Ranks stop at what production returns: with 4 chunks per search, a right chunk at rank 6 of Albert's results is a miss.

### Metrics

Each metric is a mean over the questions it applies to, overall and per question type. The latency (p50, p95) is that of a whole agent run, what the user waits for.

- **hit@k**: share of questions with a chunk of the right document in the first k chunks of the first search (chunks, not distinct documents).
- **found**: share of questions where any search returned a chunk of the right document.
- **mrr**: mean of 1 / rank of the first right chunk in the first search.
- **empty_rate**: share of questions with no chunk at all (counted as misses).
- **no_search**: share of questions answered without a search.
- **correct**: the answer gives the key facts of the expected answer.
- **faithful**: every claim comes from the returned chunks. Answers without a search don't count. The judge is strict: general knowledge added to a right answer fails it.
- **memory_correct**: the answer without documents is correct.

### Outputs

Everything is written to the dataset's `output/` folder:

- `state/<index>.json`: the Albert collection and the id of each document. It belongs to the Albert account that indexed it: with another key, index under another `--index-name`.
- `parsed/<index>/`: the parsed Markdown, to inspect parsing issues. Documents already parsed with the same `RAG_DOCUMENT_PARSER` are reused unless they changed; delete the folder to parse them again.
- `answers/<model>/<date>.json`: the answers, search queries and refs, the judge's reasons, the models and the commit.
- `runs/<run id>.json` (with `--save`): the scores, the settings and the commit, without any question or answer text.

To index again, delete `state/<index>.json` or use another `--index-name`. The old Albert collection is not deleted. After a failure, the documents already stored are kept in `state/<index>.json.partial`, and indexing again resumes from there, unless one of them changed since. Indexing fails if Albert ends up with more documents than the dataset (an upload stored twice after a timeout): index again under another `--index-name`.
