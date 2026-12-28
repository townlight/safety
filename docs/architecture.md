<a id="civicsafety-architecture"></a>

# Townlight Safety Architecture

Townlight Safety v0.1.1 is a deterministic FastAPI module over Townlight Core. It provides non-CJIS public-safety administrative support while explicitly avoiding CAD/RMS integration, dispatch, enforcement, investigations, evidence workflows, and other high-risk decision surfaces.

![Townlight Safety architecture](architecture-civicsafety.svg)

## Shipped (module package)

- Non-CJIS policy/SOP answer drafts with citations.
- Training checklist scaffolds for supervisor review.
- PIO-reviewed public-information drafts.
- Aggregate public-statistics summaries.
- Optional SQLAlchemy workpaper persistence for training/PIO drafts.
- D20 slice: approved public information, non-sensitive training records, and reviewed aggregate statistics stored in PostgreSQL (Core `source_approval` scope `safety-d20` plus `civicsafety_d20_*` companion tables) or SQLite, with a SQLite-to-PostgreSQL migrator. Every published revision needs a different named approver bound to its exact revision and SHA-256; self-approval is prohibited; drafts, approval-only revisions, retracted releases, `internal_notes`, and training `staff_id` never appear publicly. Training-record and aggregate-statistics inputs that look like CJI are refused on save with a `CJI is excluded: ...` message and write no record or audit row; this is a conservative refusal rule, not a full CJI classifier. Every state change appends a hash-chained audit event built on `townlight_core.audit`; PostgreSQL rejects UPDATE and DELETE on the Safety audit table and enforces the approval and active-release constraints.
- Public sample UI and release gates.

## Windows candidate (unpublished)

- Townlight Safety 0.1.1 is an unpublished `inspections-preview` candidate included in Townlight for Windows 1.13.0.3 (not in Windows 1.13.0.2). The Windows host wires the D20 slice with a staff screen in the signed installer build (pinned `townlight/safety` at `ddd525604f1a345eeb11911f142894b25efb62fd`). It has no standalone installer or release, and Safety backup and restore proof on the installed product is pending. It is not police records, and it makes no live AI or LLM calls.

## Not Shipped

- Standalone release or installer for the D20 slice; Windows 1.13.0.3 includes it only as an unpublished `inspections-preview` candidate.
- Maps (D37) or other host UI beyond the Safety staff screen.
- Case management and police records.
- CJI ingestion or exposure.
- CAD/RMS integration.
- Dispatch, enforcement, investigations, or evidence workflows.
- Legal advice.
- Live public-safety connectors.
- Live LLM or AI calls.
