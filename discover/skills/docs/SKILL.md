---
name: docs
description: Read a project's documentary record — PRDs, requirements documents, specifications, design docs, ADRs, wiki pages — and extract the requirements, user-workflow evidence, domain vocabulary, and invariants it states. Use when profiling an unfamiliar project, gathering requirements, or establishing what a system was supposed to do. Emits the discover:docs contract.
argument-hint: "[path] [--run <id>] [--budget N]"
---

# docs

Read what this project wrote down about itself, and extract what it says the system is
supposed to do.

This is the second gate phase: `journeys`, `topology`, and other consumers all read from
the record this phase produces, so they read it once and agree about it.

Reference: `${CLAUDE_PLUGIN_ROOT}/references/doc-sources.md`
Contract: `${CLAUDE_PLUGIN_ROOT}/references/contracts/docs.schema.json`
Example: `${CLAUDE_PLUGIN_ROOT}/references/contracts/examples/docs.example.json`

When the invoking skill asks for this contract's schema, also reply with the absolute path of `${CLAUDE_PLUGIN_ROOT}/references/contracts/docs.schema.json`.

## Usage

    /discover:docs [path] [--run <id>] [--budget N]

Handed `--run <id>`, run `runfiles.py join [path] --run <id>` and use the `directory`
and `scan_root` it prints; otherwise run `runfiles.py open [path] --skill discover:docs`
and use the same. `<run_dir>` below is that `directory`; read the target at `scan_root`.

`--budget N` is the number of documents to deep-read; the default is 150. The budget
applies only when subagents can be dispatched; otherwise see the no-subagent fallback.

## Input

You are normally handed a `discover:stack` contract; use `inventory.docs` and
`inventory.docs_sites` as your in-repo census. You may also be handed external
document pointers — URLs, wiki locations, local paths.

**Standalone invocation:** if you were not handed a `stack` contract, invoke
`discover:stack` first, handing it `--run <run_id>` and the target, and use its output. If you were not given external pointers and
you are running in a conversation with the user, ask once whether any requirements
documents, PRDs, or specifications live outside the repository, and accept "none".

## Output location

`merge` writes the run's `docs.json` and prints its path; reply with the run id, that path
and the summary, not the JSON. Never write into the target repo yourself; storing the
contract writes only the run database. A run holds one `docs.json`: a second `merge` in
the same run is refused (`--force` replaces it in a fix loop), so a second pass needs a
new run. In the no-subagent fallback, claim the draft with
`runfiles.py draft [path] --run <run_id> docs.json`, which prints its path; write the
contract there with `run_id` set to the run's id, then check and seal it with
`uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/validate.py docs --run <run_id>`
(`python3` when uv is unavailable), which prints the sealed path.

## Procedure

1. **Resolve sources.** For each in-repo document, the capability is Read. For each
   external pointer, match it to a capability that is already available in this
   session per the source-tier table. Record every resolved source in
   `sources_available[]` with the capability you used.

2. **Record what you cannot reach.** A pointer with no matching capability goes in
   `unavailable_sources[]` with a reason and a `suggested_remedy` drawn from the remedy
   table. Then continue — an unreachable source is a reported gap, never a stop.

3. **Census.** For every candidate, record locator, title, headings, and
   `last_modified`. Correct the inventory's `doc_type_guess`, which is a path-based
   guess made without reading anything.

4. **Rank** by the signals in the reference, in the order given.

5. **Find the work dir.** This skill's scratch directory in the run:

       python3 ${CLAUDE_PLUGIN_ROOT}/scripts/runfiles.py scratch [path] --run <run_id> --skill discover:docs

   Call the directory it prints `<work_dir>`. `plan` refuses a run whose work dir already
   holds a plan, so a second pass needs a new run. Write the ranked candidate list to
   `<work_dir>/ranked.json`: an object with three keys, `sources_available` and
   `unavailable_sources` (the arrays from steps 1 and 2) and `documents`, the candidates
   best first. Each document has `locator`, `doc_type`, `title`, and `last_modified`
   (`null` when unknown), and optionally `why`, a short reason that is kept with the
   document if it falls below the budget.

6. **Plan the batches.**

       uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/docs_fanout.py plan --run <run_id> [--budget N]

   Pass `--budget` only when the user gave one. The script assigns corpus ids, cuts the
   top `N` documents into batches of 10, writes `plan.json` and one `batch-<id>.json`
   manifest per batch, and puts everything below the line in the plan's deferred list.
   It prints one JSON line with each batch's `batch_id`, `manifest`, and `extract`.
   If `uv` is not installed, run the same path under `python3` — this script declares no
   dependencies — and mention the fallback in your summary. Exit 2 means the inputs are
   unusable: stop and report the error it printed.

7. **Dispatch the readers.** Start one `general-purpose` subagent per batch, at most
   five running at once. Give each the absolute path of
   `${CLAUDE_PLUGIN_ROOT}/references/docs-batch-reader.md` and its manifest path, and
   tell it to follow that reference. A reader reads its documents, writes
   `<work_dir>/extract-<id>.json`, and replies with one status line. The main session
   does not read extract files; it records only each reader's one-line status. A reply
   that is not the one-line form (`<batch_id> ok <read>/<total>` or
   `<batch_id> failed: <reason>`) is recorded as failed in your tally and its text is not
   relayed. The batch's extract file, if any, is still judged by the merge, which is
   authoritative: if the extract is valid its documents are merged anyway, and the
   merge summary's `failed_batches` decides what is reported. Keep a failed reason to
   one short sentence.

8. **Merge.**

       uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/docs_fanout.py merge --run <run_id>

   It reads `plan.json` and the extracts in `<work_dir>`, writes the run's `docs.json`, and
   prints a one-line JSON summary (`out`, `found`, `read`, `deferred`,
   `below_budget`, `failed_batches`, `failed_documents`, `requirements`,
   `journey_evidence`, `glossary`, `coverage_confidence`). A batch whose extract is
   missing or invalid is reported there and its documents land in `deferred[]`; it is a
   gap, not a stop. Same `python3` fallback as step 6. Exit 2 means the merge could not
   run (for example a missing or invalid `plan.json`, or a `docs.json` already in the run):
   stop and report the error it printed.

9. **Reply** with the contract path and a short prose summary from the merge summary:
   how many documents you read out of how many you found, which batches failed, and
   anything you could not reach.

**No-subagent fallback:** If your harness cannot dispatch subagents (no Task tool), do
the reading yourself. This includes running as a subagent. Skip steps 5 to 8 and
deep-read down the ranking to a 25-document budget:

- Each document read becomes a `corpus[]` entry with `read: full` or `read: skimmed`
  and an `authority` value. Each document below the line becomes a `deferred[]` entry
  with `why_deferred: "below the 25-document inline read budget (no subagent dispatch
  available)"`.
- **Extract requirements.** A requirement is a statement about what the system must,
  should, or may do. Give each one an id, its `modality`, the actors it names, any
  acceptance criteria stated alongside it, any preconditions the document states, and
  `source_refs` pointing at the document and a heading anchor. A statement with no
  `source_refs` does not ship.
- **Record `staleness`** per requirement: the document's `last_modified`, any version
  or release identifiers the text names, and any status the document states about
  itself ("draft", "approved", "superseded by X").
- **Extract `journey_evidence`**: narratives describing what someone does with the
  system, with an actor and an entry-point hint where the text gives one. Evidence for a
  later phase, not conclusions.
- **Extract `glossary` and `domain_invariants`**: the project's own terms, and the
  statements that must always hold ("an order never leaves the cancelled state").
- **Record `open_questions`**: things the documentation raises but never settles.
- Set `coverage_confidence`: `high` when you read the normative documents and nothing
  important was unreachable; `partial` when the budget or an unavailable source left a
  real gap (never higher than `partial` when anything was deferred); `low` when there is
  essentially no documentation.
- Emit the contract per "Output location", then the summary. It states how many
  documents you read out of how many you found, names anything you could not reach, and
  says that the 150-document budget needs subagent dispatch.

## Rules

- **Never build a retrieval mechanism.** Use a capability that already exists in this
  session, or record the source as unavailable with a remedy. Do not scrape, do not
  construct URLs you were not given, and do not install anything.
- **Never read source code to verify a requirement.** You extract what the documents
  say. Whether the code agrees is your caller's finding to make, not yours.
- **Emit `journey_evidence`, never candidates.** Forming and ranking user-workflow
  candidates belongs to `discover:journeys`. Handing it evidence is the job; handing it
  conclusions takes its job away.
- Every requirement, evidence item, and glossary entry carries `source_refs`.
- Do not describe strategy, coverage, boundaries, or fixtures of any kind. This phase
  reports what the documents state; consumers decide what to do with it.
- A repository with no documentation is a legitimate finding: empty arrays and
  `coverage_confidence: low`, said plainly. Do not pad it with inferences from code.
