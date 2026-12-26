<a id="civicsafety-architecture"></a>

# Townlight Safety Architecture

Townlight Safety v0.1.1 is a deterministic FastAPI module over Townlight Core. It provides non-CJIS public-safety administrative support while explicitly avoiding CAD/RMS integration, dispatch, enforcement, investigations, evidence workflows, and other high-risk decision surfaces.

![Townlight Safety architecture](architecture-civicsafety.svg)

## Shipped (module-side)

- Non-CJIS policy/SOP answer drafts with citations.
- Training checklist scaffolds for supervisor review.
- PIO-reviewed public-information drafts.
- Aggregate public-statistics summaries.
- Optional SQLAlchemy workpaper persistence for training/PIO drafts.
- D20 slice (module-side only): approved public information, non-sensitive training records, and reviewed aggregate statistics stored in PostgreSQL (Core `source_approval` scope `safety-d20` plus `civicsafety_d20_*` companion tables) or SQLite, with a SQLite-to-PostgreSQL migrator. Every published revision needs a different named approver bound to its exact revision and SHA-256; self-approval is prohibited; drafts, approval-only revisions, retracted releases, `internal_notes`, and training `staff_id` never appear publicly. Training-record and aggregate-statistics inputs that look like CJI are refused on save with a `CJI is excluded: ...` message and write no record or audit row; this is a conservative refusal rule, not a full CJI classifier. Every state change appends a hash-chained audit event built on `townlight_core.audit`; PostgreSQL rejects UPDATE and DELETE on the Safety audit table and enforces the approval and active-release constraints.
- Public sample UI and release gates.

## Not Shipped

- Windows host wiring, staff screens, installer, or released product for the D20 slice.
- Maps (D37) or other host UI.
- Case management and police records.
- CJI ingestion or exposure.
- CAD/RMS integration.
- Dispatch, enforcement, investigations, or evidence workflows.
- Legal advice.
- Live public-safety connectors.
- Live LLM or AI calls.
