# learning-system — the recall plumbing

Three dependency-light modules that the message bus, the knowledge commons and the prompt guard
import. **Dormant until you wire it.** Nothing here runs on its own, nothing phones anywhere, and
with no configuration the importing tools degrade gracefully rather than failing.

| File | What it is | Used by |
|---|---|---|
| `scrub.py` | Redacts secret-shaped strings from text before it is written to disk, and reports **how many** substitutions it made so nothing is silently redacted. | the bus (write-time scrubbing), the prompt guard |
| `config.py` | Where the corpus lives and what counts as indexable. Reads `LEARNING_DATA_DIR`; falls back to a sibling directory of the repo. | `rag.py`, the commons |
| `rag.py` | Index/query loop over the corpus. Speaks to any OpenAI-compatible `/v1/embeddings` endpoint for semantic recall, and degrades to keyword matching without one. | you, directly |

## The corpus is yours and it is not in this repository

By design, the notes being indexed live **outside** any git repo — a plain directory of markdown you
can also open in a notes app and read by hand. This distribution ships the *code*, never a corpus.
That separation is the point: recall material accumulates as ordinary files you own, so it survives
any single tool, and no part of it is committed by accident.

```bash
export LEARNING_DATA_DIR=/path/to/your/notes    # a directory of markdown; created if absent
python3 learning-system/rag.py index            # build or refresh the index
python3 learning-system/rag.py query "how did we handle auth refresh?"
python3 learning-system/rag.py query "..." --k 8 --json
```

Semantic search needs an embeddings endpoint (any OpenAI-compatible `/v1/embeddings`, local or
hosted); set it per `rag.py`'s header. Without one, `query` still works by keyword — less precise,
zero setup, no network.

## Honest limits

- `scrub.py` is a **pattern** layer. It reliably catches the credential shapes it knows and cannot
  catch a secret that looks like ordinary prose. It is a safety net over a policy, not a substitute
  for one. The stronger control is `scripts/prompt-guard/`, which matches values read from your own
  secret files rather than guessing shapes.
- Retrieval quality is only as good as the corpus. An empty or stale directory returns little, and
  `rag.py` will tell you the count it matched rather than implying more.
- These three modules are exercised indirectly by `scripts/bus/test_core.py` (which asserts
  scrub-on-write against fake credentials) and `scripts/commons/test_core.py`. `rag.py`'s indexing
  path has no suite in this distribution — it needs an endpoint and a corpus to be meaningful, and a
  test that stubs both would prove only that the stubs work.
