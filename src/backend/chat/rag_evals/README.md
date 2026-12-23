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
{"id": "b3-prix", "question": "Combien coûte un extrait de casier judiciaire (bulletin n°3) ?", "document": "casier-judiciaire-bulletin-3.md", "expected_answer": "Il est gratuit.", "expected_spans": ["Vous pouvez l'obtenir gratuitement."], "type": "Usuelle"}
```

| Field | Required | Used for |
| --- | --- | --- |
| `id` | yes | a unique id |
| `question` | yes | what the agent is asked |
| `document` | no | the file in `documents/` that answers it: retrieval scores |
| `expected_answer` | no | the key facts of a right answer: the `correct` and `memory_correct` verdicts |
| `expected_spans` | no | the excerpts of `document`, each copied word for word, that the answer needs (not the answer itself): span scores (needs `document`) |
| `type` | no | a row of scores per type (any name but `all`) |

All fields are strings, except `expected_spans`, a list of strings. Each score uses only the questions that have its fields. Unknown fields are ignored with a warning. The dataset `name` (default: the folder's name) and `--index-name` are plain file names, without `/`. Documents no question points to are indexed too: they make the search harder, as in a real conversation. See [`example/`](example/) for a complete dataset.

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

### Compare search settings quickly

`--retrieval-only` sends each question as is to the production search, once, and scores the chunks returned. No agent, no answer, no judge: it calls no LLM, is fast, and is free of the noise of the agent's queries.

```bash
make rag-eval RAG_EVAL_DATASET=<dataset> RAG_EVAL_ARGS="--retrieval-only --save --comment hybrid"
```

The agent often searches with short keywords rather than the full question, so these scores differ from what users get. Use this mode to compare settings, then confirm the winner with an agent run. Never compare a run of one mode with a run of the other: a saved run has its `mode`, `agent` or `retrieval`.

## Read the results

Start with these:

| Metric | Question it answers |
| --- | --- |
| `found` | Did any search return a chunk of the right document? |
| `hit@4` | Was it in the 4 chunks of the agent's first search? |
| `span_recall@4` | How much of the expected spans was in those chunks, from 0 to 1? |
| `correct` | Does the answer give the expected key facts? |
| `memory_correct` | Is the answer without documents correct too? If it is close to `correct`, compare the answers question by question: the model may already know the dataset. |
| `no_search` | How often did the agent answer without searching? |
| `correct_without_span` | How often was the answer correct though the searches missed the expected spans? It came from memory or from another passage: compare with `memory_correct`. |

The answers file has every answer, search query, chunk and judge's reason: read some before trusting the figures.

## Reference

### Options

Both commands take `--dataset <folder>` (`make` sets it from `RAG_EVAL_DATASET`; default: the example) and `--index-name <name>` (default: the dataset's name). `make rag-eval` also takes:

| Option | Default |
| --- | --- |
| `--questions <n>` | all (a fixed sample) |
| `--save` and `--comment <text>` | not saved |
| `--retrieval-only` | off: the agent answers |

### What a run does exactly

- The documents are listed in the system prompt as production lists attachments, under their file names, all marked as available through tools only: none is inlined, even if it would fit.
- The agent has the production search tool and no other tool: not `summarize`, nor the tools of its model configuration (`tools` in the LLM configuration). The answer from memory has no tool at all.
- Ranks (`hit@k`, `mrr`) are those of its first search; `found` looks at all of them. An answer without a search counts in `no_search` only: it says nothing about the search settings.
- The judged answer is all the text the agent wrote, also before its searches.
- The judge (`LLM_EVAL_JUDGE_MODEL_HRID`, as for `make eval`) grades the answers. For a question with an expected answer, the agent without documents answers it too.
- A document added, removed or changed since indexing fails the run before any paid call: index the dataset again.
- As each question finishes, a line such as `3/30 GADM.Q.1: ok` (or `failed`) is printed. Questions run 4 at a time, so they finish out of order.
- Rate limits (429), a busy LLM (503) and network errors are retried. A question that still fails is printed with its error. The run is then not saved, as its scores would not be those of the whole dataset, and the command fails: run it again.

With `--retrieval-only`, instead:

- The question is the query, without a document filter, sent to `RAG_DOCUMENT_SEARCH_BACKEND` with the `RAG_SEARCH_*` settings.
- Questions without a `document` are skipped, and their number is printed. The `--questions` sample is taken first, so it is the agent run's sample.
- It reports `hit@k`, `mrr`, `empty_rate` and, with expected spans, `parsed`, `span_recall@k`, `span_mrr` and the Albert scores. With one search, `found` and `span_recall` would repeat the scores at the largest k.
- Albert being rate limited (429) or busy (503) is retried too. The latency is that of the search alone, without the waits between retries.
- No answers file is written.

Limits of measuring production as it is:

- A run costs, per question, one agent run, plus one run without documents and up to 3 judge calls.
- Ranks stop at what production returns: with 4 chunks per search, a right chunk at rank 6 of Albert's results is a miss.

### Metrics

Each metric is a mean over the questions it applies to, overall and per question type. The latency (p50, p95) is that of a whole agent run, what the user waits for.

- **hit@k**: share of questions with a chunk of the right document in the first k chunks of the first search (chunks, not distinct documents). k is 1, 4 and `RAG_SEARCH_RESULTS_COUNT`.
- **found**: share of questions where any search returned a chunk of the right document.
- **mrr**: mean of 1 / rank of the first right chunk in the first search, 0 past the `RAG_SEARCH_RESULTS_COUNT` chunks it returns (4 by default).
- **empty_rate**: share of questions that searched and got no chunk at all (counted as misses).
- **no_search**: share of questions answered without a search.
- **correct**: the answer gives the key facts of the expected answer.
- **faithful**: every claim comes from the returned chunks; naming a listed document as the source is fine. Answers without a search don't count. The judge is strict: general knowledge added to a right answer fails it. It is yes or no per answer, unlike the RAGAS faithfulness (share of supported claims).
- **memory_correct**: the answer without documents is correct.

#### Expected spans

These scores check that the search returned the passage that answers, not only a chunk of the right document. They are printed in a second table.

How a chunk is compared with the span:

1. The span is split into every group of 5 words in a row (a shorter span is one group). "You can find the Eiffel Tower in Paris" has 8 words, so 4 groups:
   - you can find the eiffel
   - can find the eiffel tower
   - find the eiffel tower in
   - the eiffel tower in paris
2. A chunk scores the share of these groups it contains. Case, accents, formatting and hyphenation don't matter.
   - A chunk ending with "…you can find the" has none: 0.
   - A chunk ending with "…you can find the Eiffel" has the first group: 1 of 4, so 0.25.
   - A chunk with the whole sentence has all 4: 1.
3. A group that also appears elsewhere in the document, such as a heading repeated in the table of contents, is not counted: finding it proves nothing.

Groups of 5 words are long enough not to match common phrases by chance. The cost: a chunk that cuts the span loses up to 4 words at the cut, which matters only for a short span.

The score counts text, not the answer: "…you can find the Eiffel" gets 0.25 without "Paris". So keep a span to the sentence that states the answer; whether the answer is right is `correct`'s job.

A chunk *holds* a span when it has at least half of the span's groups, or when at least half of the chunk is span text (a long span spread over several chunks).

With several spans, the answer needs them all: their groups are pooled, so a span of 20 words weighs more than one of 6. A chunk holding any of them is relevant.

- **parsed**: share of the span found in the parsed document, the lowest of its spans. Below 0.5, the parser lost it or it is not copied word for word: the question gets no other span score. Neither does a question answered without a search.
- **span_recall@k**: share of the spans in the first k chunks of the first search (k as for `hit@k`), from 0 to 1. This is span-level recall, as [Chroma's token-level recall](https://research.trychroma.com/evaluating-chunking), not the BEIR/MTEB recall@k, which counts whole documents. Hence "span", not "passage": in IR, a passage is a whole retrieval unit.
- **span_recall**: the same over every chunk of every search.
- **span_mrr**: mean of 1 / rank of the first chunk holding a span in the first search, 0 past the chunks it returns. When one chunk holds a span, it equals the RAGAS context precision.
- **relevant_score**, **irrelevant_score**: Albert's score of the best chunk holding a span, and of the best other chunk, in the first search. Compare them within one search method only. Each is averaged over the questions that have it, so their gap is not a per-question margin.
- **correct_without_span**: the answer is correct though the searches returned less than half of the spans: from memory or from another passage.

### Outputs

Everything is written to the dataset's `output/` folder:

- `state/<index>.json`: the Albert collection and the id of each document. It belongs to the Albert account that indexed it: with another key, index under another `--index-name`.
- `parsed/<index>/`: the parsed Markdown, to inspect parsing issues and to find the expected spans in. Documents already parsed with the same `RAG_DOCUMENT_PARSER` are reused unless they changed; delete the folder to parse them again.
- `answers/<model>/<date>.json`: the answers, search queries, chunks (document, text and Albert score), the judge's reasons, the models and the commit.
- `runs/<run id>.json` (with `--save`): the mode, the scores, the settings and the commit, without any question or answer text.

To index again, delete `state/<index>.json` or use another `--index-name`. The old Albert collection is not deleted. After a failure, the documents already stored are kept in `state/<index>.json.partial`, and indexing again resumes from there, unless one of them changed since. Indexing fails if Albert ends up with more documents than the dataset (an upload stored twice after a timeout): index again under another `--index-name`.
