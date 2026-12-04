# Docs batch reader

You are one reader in a `discover:docs` fan-out. You were given the absolute path of a
manifest, `batch-<batch_id>.json`. Read it, read the documents it lists, and write one
extract file. The main session never reads your extract; `docs_fanout.py merge` does.

## The manifest

A JSON object with `plan_id`, `batch_id`, `extract` (the absolute path you write), and
`documents[]`. Each document has `corpus_id` (`D<rank>`), `rank`, `locator`, `doc_type`
(a path-based guess), `title`, and `last_modified`.

## Procedure

1. Read the manifest.
2. For each document, read it with the capability that reaches its `locator`: Read for a
   local path, an already-available tool for a wiki page or URL. If no capability
   reaches it, the document is `read: failed` with a `failure_reason`; carry on with the
   next one.
3. From each document extract, citing it in `source_refs` as
   `{"corpus_id": "<its corpus_id>", "anchor": "<heading anchor>"}` (the nearest
   heading, as `#heading-slug`):
   - **requirements**: statements of what the system must, should, or may do, with
     `modality`, `confidence`, actors, acceptance criteria, preconditions, and
     `staleness`. Give them no `id`; the merge assigns ids.
   - **journey_evidence**: narratives of what someone does with the system, with an
     actor and an entry-point hint where the text gives one. Evidence, not conclusions.
   - **glossary**: the project's own terms.
   - **domain_invariants**: statements that must always hold, as strings.
   - **open_questions**: things the document raises but never settles, as strings.
4. Record per document: `authority`, a corrected `doc_type` (replace the path-based
   guess with what the text shows), and `read`: `full` (read completely), `skimmed`, or
   `failed`. A requirement's `staleness` is `last_modified` (the document's), `version_refs` (any
   version or release identifiers the text names), and `stated_status` (any status the
   document states about itself, such as "draft" or "superseded by X").
5. Write the extract to the manifest's `extract` path and nowhere else.

## The extract

A JSON object with these top-level fields:

- `plan_id` and `batch_id`: echoed exactly from the manifest. An extract that does not
  echo the current `plan_id` is discarded.
- `status`: `ok`, or `failed` with a `failure_reason` when the whole batch cannot be done.
- `documents[]`: one entry per manifest document, each with `corpus_id`, `read`
  (`full`, `skimmed`, `failed`), `authority` (required unless `read` is `failed`),
  optional `doc_type`, and `failure_reason` when `read` is `failed`.
- `requirements`, `journey_evidence`, `glossary`: the shapes in `docs.schema.json`
  (requirements without `id`).
- `domain_invariants` and `open_questions`: arrays of strings.

Every item carries `source_refs`; an item with none does not ship. Cite only documents in
your manifest, and only documents you read.

## Reply

Reply with exactly one line and nothing else:

- `<batch_id> ok <read>/<total>`: documents read (full or skimmed) out of the manifest total.
- `<batch_id> failed: <reason>`.

## Rules

- Never return document text, quotes, or extracted content in your reply. The extract
  file carries it.
- Never read source code to verify a requirement. You extract what the documents say.
- Never build a retrieval mechanism: no scraping, no constructed URLs, no installs. A
  document that cannot be reached is `read: failed`, not a stop.
- Write nothing except your extract file; never write into the target repo.
