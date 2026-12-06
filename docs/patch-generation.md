# Patch generation

A patch is a **proposal**: proposed file contents and unified diffs, stored in the database apart from the repository. ForgeOS never applies it.

## The proposal store

The patch step gets a fresh in-memory `ProposalWorkspace` behind the `proposal_store` tool (`patch:propose`). Agents never write diffs themselves. For each file, the store does the following:

1. **Checks the path** with `check_change_path` against the snapshot ([execution-security.md](execution-security.md)). Refusals are recorded with a reason.
2. **Reads the base content exactly.** It uses `read_raw`, the unredacted bytes needed for a correct diff; that text never goes to a model, a finding or a log. It then checks the content against the snapshot's recorded SHA-256.
3. **Converts the proposed text to the file's line endings.** CRLF files stay CRLF. New, mixed or newline-free files use LF.
4. **Refuses unusable changes:**
   - no-op changes;
   - NUL bytes;
   - files over 512 KB;
   - more than 20 files;
   - a total over 2 MB.
5. **Computes the diff** (`diffs.make_diff`) and the base and new SHA-256.

Diffs split on `\n` only, so `\r\n` stays in each line. A missing final newline is marked `\ No newline at end of file`, so `apply_unified_diff(base, diff) == proposed` holds exactly. This is property-tested on thousands of random inputs, including CRLF, empty files, additions and deletions.

The patch **digest** is the SHA-256 over the sorted (path, change type, base hash, new hash) entries. An approval is bound to it.

## Generators

| Generator | When | Labelled |
|---|---|---|
| `placeholder` | Default; also the fallback when the provider is off, fails or returns nothing usable | `simulated: true`. Each planned file gets one marked comment, `ForgeOS proposal [SIMULATED placeholder - not an implementation]`, in the file's comment syntax; files without a known syntax are refused. Planned test files get a skipped test stub (pytest/unittest skip, or `it.todo`). User text inside the marker is flattened to one line, with comment terminators removed |
| `ai` | `FORGE_ENGINEERING_USE_LLM=true` and the provider returns applicable edits | `simulated` mirrors the provider: the mock provider is labelled `[SIMULATED]` |
| `manual` | A person submits a revision through the API or UI | `simulated` stays true while placeholder files are carried forward unchanged |

### AI edits

One `CompletionRequest` goes through the existing `LLMProvider` interface:

- **System message:** the fixed `PATCH_SYSTEM_INSTRUCTIONS` and nothing else.
- **User message:**
  - the task inside `<task>`;
  - the requirement list;
  - the planned files;
  - the **secret-redacted** file contents inside `<untrusted_repository_data>`, with at most 120 000 characters of file content in total.
- **Output:** JSON `{summary, edits[]}`, where each edit is `{path, search, replace}`.

An edit is applied only when all of these hold:
- its path is in the plan;
- its search text occurs **exactly once** in the real base content (after line-ending conversion);
- it is the only edit for a new file, with an empty search;
- the file has at most 20 edits.

Everything else is refused and recorded: other paths, missing or ambiguous matches, and malformed JSON. If nothing applies, the placeholder is used and a note says why.

A Claude Code subscription is not an API key and is never used. Without `FORGE_LLM_API_KEY`, the provider is the labelled mock.

## Revisions by a person

`POST /engineering-tasks/{id}/patches/{version}/revisions` takes up to 20 files: `add`, `modify` or `delete` with content, or `revert` to drop a file from the proposal.

- The new version starts from the previous one's files and replaces the edited ones.
- Every file is re-validated through the same store.
- An unsafe path or unusable content gives **422**, and nothing is stored.
- The request must name the current version, otherwise **409**. Two people can't overwrite each other.
- A review job runs for the new version.
- Any earlier decision is invalidated.

## Stale and conflicting proposals

**Freshness** compares the patch with the project's newest completed snapshot of the same repository link:

| Status | Meaning |
|---|---|
| `current` | The patch is based on the newest snapshot |
| `compatible` | A newer snapshot exists, but no patched file differs |
| `stale` | A patched file changed or disappeared, an added path now exists, the repository was relinked, or the base snapshot was deleted |

A stale patch can't be approved (409). It is recorded as a failed `freshness` check when the review re-runs, and the API computes freshness live for every patch view.

**Concurrent changes:**
- the task's optimistic `version` is enforced on edits;
- revisions require the current patch version;
- there is at most one active job per task;
- job results are discarded if the task moved on while the job ran.
