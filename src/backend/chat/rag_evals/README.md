# RAG retrieval eval

Measures whether the Albert search returns the right document for each question of a dataset. It is separate from the agent evals in `chat/evals/` (`make eval`): no shared datasets, runs or baselines.

Pick the dataset with `--dataset` (default `anssi`) on every command. Each dataset has its own index (named after it), its runs under `runs/<dataset>/` and its baseline `baselines/<dataset>.json`, both gitignored.

## Datasets

### `anssi`: ANSSI "Mes Questions Cyber"

196 questions over 10 ANSSI guides (PDFs), so it also tests PDF parsing.

The questions and the guide list come from [`betagouv/anssi-recommandations-cyber-data`](https://github.com/betagouv/anssi-recommandations-cyber-data) (`donnees/`). Both CSVs are downloaded to `data/source/` on first use, at a pinned commit (`SOURCE_COMMIT` in `anssi.py`), as the upstream set still changes. The repository is Apache-2.0, but the questions CSV says "fourni à des fins de développement uniquement" and we have not confirmed with ANSSI whether that restricts reuse, so the CSVs, PDFs and parsed Markdown stay in the gitignored `data/` directory.

The obsolete GHOM guide is dropped.

The guide URLs of the CSV are dead, so `anssi.py` maps them to their current ones. The PDFs are downloaded to `data/corpus/<REF>.pdf` when indexing, except GSNC (SecNumCloud v3.2): its [link](https://cyber.gouv.fr/documents/388/secnumcloud-referentiel-exigences-v3.2.pdf) returns an HTML page to scripts, so open it in a browser and save it as `data/corpus/GSNC.pdf`. The baseline used the file with SHA-256 `4d0f37a84f53321ffd210f7b85f02d79b6ff9df75b98aef4d9345109c5d9dbae`. Do the same for any guide that moves again: the indexer uses local files first and rejects anything that isn't a PDF.

### `service-public`: Service-Public.fr

300 questions over the 3,572 pages of Service-Public.fr, from DINUM's [`AgentPublic/service-public`](https://huggingface.co/datasets/AgentPublic/service-public) (Licence Ouverte 2.0). The pinned snapshot (`SNAPSHOT` in `service_public.py`, about 200 MB) is downloaded to `data/service-public/` on first use.

Pages list related questions, most of them the title of a "Questions ? Réponses !" page. A question is kept when it is its page's title and appears in no page body, with that page as gold, and a fixed sample of 300 is drawn. Pages are indexed without their title, so the search has to find the page that answers the question rather than the one whose title matches it. Pages are plain text: this set tests search, not parsing. Question types are the page audience (`Particuliers`, `Professionnels`).

## Prerequisites

- Set your own `ALBERT_API_KEY` in your dev env: the collections are created in your Albert account.
- For ANSSI, `OCR_HRID` must be a model of your `LLM_CONFIGURATIONS`.
- Run `docker compose build app-dev` to install the dev dependencies (`pyarrow`).

## Run

```bash
# Once per dataset: get the documents, parse them if needed, store them in a
# new Albert collection (state in data/state/<dataset>.json)
make rag-eval-index RAG_EVAL_ARGS="--dataset service-public"

# Run and save
make rag-eval RAG_EVAL_ARGS="--dataset service-public --save --comment 'baseline semantic t0.6'"

# Promote the latest saved run to baselines/service-public.json
make rag-eval-baseline RAG_EVAL_ARGS="--dataset service-public"

# Try a variant; it is compared with baseline:<dataset> when that file exists
make rag-eval RAG_EVAL_ARGS="--dataset service-public --method hybrid --no-score-threshold --save --comment 'hybrid'"
```

Index ANSSI with `AdaptivePdfParser`, the parser production uses (the settings default is `AlbertParser`). The Make targets take no env, so use `docker compose run`:

```bash
docker compose run --rm -T \
  -e RAG_DOCUMENT_PARSER=chat.agent_rag.document_converter.parser.AdaptivePdfParser \
  -e OCR_HRID=<an OCR model of your LLM configuration> \
  app-dev python manage.py rag_eval_index --dataset anssi
```

The default search is production's (no method, so semantic, with a 0.6 score threshold), with `limit` 20 so every k is computed from one call. Options: `--method semantic|lexical|hybrid`, `--limit`, `--score-threshold` or `--no-score-threshold`, `--index-name`, `--against <run id | latest | baseline:<name>>`.

## Metrics

- **hit@k**: share of questions where a chunk of the gold document is in the first k chunks. Ranks count chunks, not distinct documents, because the agent sees chunks: k=4 is production, k=5 matches the ANSSI eval's top-5 sources, hit@1 is top-1.
- **mrr**: mean of 1 / rank of the first gold chunk.
- **empty_rate**: share of questions with no result above the threshold; they count as misses.
- **latency**: p50 and p95 of the search call.

Each metric is given for all questions and per question type.

## Comparing runs

Deltas are candidate minus reference. `*` marks a delta on `all` with p < 0.05 for hit@4, hit@5 and mrr, from a paired permutation test over questions.

The comparison is refused when the question sets differ (`dataset_sha256`). It warns, but still compares, when the Albert models, the collection, the parser or the indexing date changed: re-index and re-run the baseline before trusting such a delta.
