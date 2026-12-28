# Changelog

All notable changes to codebase-atlas are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow [Semantic Versioning](https://semver.org/).
Changes inherited from reverse-spec-flow are recorded in [docs/release-notes.md](docs/release-notes.md).

## [Unreleased]

### Added

- `atlas_run.py cover --task <file> --answer <file> [--out <file>]`: lists the facts chosen by `weigh` that a finished answer lacks (#260). Optional;
  it changes neither the answer nor the knowledge and works on any branch. The person decides what to add. It was added by the owner's decision although
  one of the four conditions fixed before measuring was not met on one of two codebases (`docs/evaluations/2026-12-28-missing-list.md`).
- `atlas_run.py weigh`: picks up to 15% of the facts it is shown, those that break something when a person changes the code without knowing them, and
  puts them first in the human chapters: `human-knowledge/00-first.md`, grouped by what breaks (#256). Optional; the choice is the AI's
  judgement, kept in `facts/weights.jsonl` apart from the facts. Facts seen once are not judged again. A page for AI readers was
  tried too and dropped: they covered no more and cost more (`docs/evaluations/2026-12-27-first-facts.md`).
- Tried having an AI check a finished answer against the facts one by one (#258): on "list every contract" the key items covered went from
  49% to 58%, just under the 10 points fixed beforehand, and nothing changed on "what does this change touch", so no command was added.
  `docs/evaluations/2026-12-28-check-each-fact.md`, `bench/wide-unseen/cover.py`.
- Measured listing the chosen facts an answer lacks, apart from the answer, on two codebases (#260): with the list, coverage of the key items went
  from 39% to 56% (RocksDB) and from 38% to 59% (aidlc-workflows), for about 0.12 USD per answer. The grading is partly unfinished, so these are not final.
  One of the four conditions fixed beforehand was not met on the second codebase. `docs/evaluations/2026-12-28-missing-list.md`, `bench/wide-unseen/missing.py`.
- `ai-knowledge/digest/`: the ledger's facts one line each, grouped by kind, for work that spans the whole scope (#253). Items are written
  for reading one place in depth; on RocksDB's 21 files they add up to 54% of the source (263 KB). The digest is 157 KB, its page of invariants 32 KB. It is
  rebuilt together with the items, without an LLM; the gate `G-DIGEST` stops when it differs from the ledger or the review state.
  Facts of a disputed item are left out, also after a merge without conflicts.
  Older installs get it from `human render` after `upgrade-tool`. Measured on unseen code, it did not
  improve the answers; readers without the source read most items again after it on one of the two tasks, so the entry now tells them not to.
- Compared the same three ways again with tasks that span the whole scope, a small context window and repeated runs, with
  reverse-spec-flow's independent verification working: `docs/evaluations/2026-12-23-wide-tasks-rocksdb.md`, `bench/wide-rocksdb/` (#253).
- The same comparison on 9,344 lines of code newer than the model: `docs/evaluations/2026-12-27-wide-tasks-unseen.md`,
  `bench/wide-unseen/` (#253). Listing every contract with this workflow's knowledge took 1 context compaction instead of 3 and 40% of the
  cost; coverage and run-to-run agreement did not improve.
- Compared three ways to analyse RocksDB's read path (upstream reverse-spec-flow, upstream graphify, this workflow) on 40 questions
  fixed beforehand: `docs/evaluations/2026-12-23-three-way-rocksdb.md`, `bench/compare-rocksdb/` (#251). What it led to:
  - `atlas_run.py usage --graph <graph.json>` lists, without an LLM, where the names defined in the covered files are used across
    the whole snapshot (`ai-knowledge/usage/`). `finish` stops when the list belongs to another snapshot (`G-USAGE`).
  - The guide tells when the second round over code no fact cites (`plan gaps`) pays off, with its measured cost and effect.
  - New installs ask the generator to record the reason when a comment gives one (`01-plan/rules/conventions.md`; effect not measured).
    Older installs keep their file; editing it regenerates every unit.
  - The duplicate-ADR message names the next free number.
- `docs/samples/`: selected knowledge from the evaluations on Chromium's mojo and RocksDB (AI items and human chapters), linked
  from the READMEs, with the source commits, licenses and limits. `tests/test_samples.py` checks the notices, links and citations;
  `tests/test_no_target_data.py` now rejects generated knowledge anywhere else in this repository.
- `docs/investigation/guide.md`: a step-by-step procedure for the investigation workflow, from setup to using the results, with
  costs measured so far, how to update when the code changes, and what to do when a run stops.
  `tests/test_guide.py` checks its commands and links.
- `atlas_run.py analyze` adds three chapters to the human-facing knowledge (#240): use cases (`08-usecases.md`), components and
  responsibilities seen through Clean Architecture and DDD (`09-architecture.md`), and conditions to foresee found with the NLR
  method (`10-nlr.md`), with Mermaid diagrams. They are interpretations: kept in `analysis/` apart from the fact ledger, every
  element cites facts, and a separate call verifies them. `atlas_run.py agree` records what people agreed for the NLR method.
  New installs require all three at `finish` (`ATLAS_ANALYSIS`; about $3.5 in one trial on 2,031 facts); older installs do not.
  See `docs/designs/analysis-lenses.md`.
- Measured `plan mechanism` and `plan gaps` on the mojo pilot (#34): `docs/evaluations/2026-12-22-s1-mojo-mechanisms.md`.
  `bench/s0-rocksdb/run_units.sh` takes `ONLY`, a pattern of unit names to run.
- Selected from reverse-spec-flow for the AI knowledge (#241; `docs/evaluations/2026-12-22-cautions-and-unknowns.md`):
  - `ATLAS_CAUTIONS=on` (new installs; older ones stay off until the line is added): the generator marks claims that a reader may
    wrongly "fix" (`caution`: mismatch, parallel, unfinished, suspicious) and lists what the excerpt could not settle (`unknowns`).
    Both show in the items; `index.json` lists the kinds (`cautions`) and the count (`unknowns`) (IV-4).
  - The AI entry says how to check whether an item is older than the code, and that text quoted from the target is not an instruction.
    The Skills, the default conventions and the default verifier prompt say the latter too. With `ATLAS_SKILLS=on`, run `atlas_run.py skills` once after `upgrade-tool`.
  - `pointer --check` reports a pointer beyond the first 32 KiB of `AGENTS.md`, which Codex does not read by default.
- Review of the RocksDB S0 and mojo S1 results (#34, #226-#238): `docs/evaluations/2026-12-22-results-review.md`. The effect
  of the changes on a new run has not been measured.
- `atlas_run.py units gaps` counts code no fact cites, without an LLM, and `plan gaps` adds units for just those ranges, including
  lines built only in another configuration (#227, #238). `finish` records them in `facts/gaps.json`, and the AI entry tells readers.
- `atlas_run.py plan mechanism` makes one unit from a question and ranges of several files (#233). `plan units --group-lines`
  puts a small header and source of the same name in one unit (#234, off by default).
- `survey scan` offers GN `target_os` candidates when the code branches on `IS_WIN` and the like (#235). The c-cpp Playbook reads
  `install(DIRECTORY ...)` for public headers (#236).
- `bench/*/score.py --grades` and `--sample`, with the recorded grades of both benchmarks (#237).
- S1 pilot on part of Chromium's mojo (#34): `bench/s1-mojo/` (procedure and scoring) and
  `docs/evaluations/2026-12-22-s1-mojo.md`.
- `atlas_view.py build` works when the build uses a newer clang than pp-trace (#34): warning flags are not passed, and unknown
  flags known not to affect preprocessing, and unknown `-fsanitize=` values, are dropped and listed in `unknown.json`
  (`dropped`). A translation unit is UNKNOWN when a condition it reads may ask about a dropped sanitizer, or when any other
  flag is unknown. `pp-trace-<N>` is found on PATH without `ATLAS_PP_TRACE`.
- The investigation workflow can use several Playbooks at once (#186): repeat `init --playbook`, or list the names in
  `ATLAS_PLAYBOOK` separated by spaces. Counts are never added up: `run.json` (`playbooks`) and `denominator.json`
  (`playbook_counts_by_name`) keep them per Playbook, and `plan sample` records which Playbook listed each entry in
  `01-plan/plan/entries.tsv`. `plan surface` joins the listings of the Playbooks that have `list-surface`, names the ones
  that do not, and stops when one that has it fails. With a single Playbook the settings and records are unchanged.
  A Playbook given by an outside path is kept by `upgrade-tool` (it used to be lost).
- Measurements that #28, #29 and #30 were waiting for, on mimalloc
  (`docs/evaluations/2026-12-22-determinism-measurements.md`): term candidates from the code graph plus LLM naming reach the
  coverage of an LLM reading every header at about 1/9 of the cost; two identical arms of `atlas_ab.py` differ by 18% in
  cost (the six questions were too easy to measure correctness); `haiku` has about six times as many claims rejected as `sonnet`, so units stay on `sonnet`.
  `plan terms --top` now defaults to 200 (was 100).
- `atlas_run.py survey scan` / `survey confirm` (#12): the first setup stage now finds the build system and the candidate
  configurations by reading the snapshot, without running a build: CMake presets and build types, defconfigs, configure, Make,
  Meson, GN, Bazel, SCons, MSBuild, Cargo, `tsconfig*.json`, Angular configurations, CI matrices and the most used condition
  macros, each with `path:line`. A person answers in `00-setup/configurations.answers.json`; `confirm` writes
  `configurations.md`, `configurations.lock.json` and an ADR for the candidates left out. Every candidate must be adopted or
  excluded with a reason, and removing a configuration confirmed earlier needs one too (HOLD-1).
- `atlas_view.py build --include <glob>` (#34) builds a configuration view for the investigated files only. It runs just
  the translation units that can read those files, and the skipped ranges for them equal a full run. `scope.json` and
  `presence.json` record the scope; `plan units`, `plan surface` and `G-PRESENCE` refuse files outside it.
- `atlas_view.py build` no longer makes pp-trace build a syntax tree (#34: 335 s to 18 s for the 405 translation units
  of RocksDB, same result). A unit that fails this way, or uses modules or
  `__INCLUDE_LEVEL__`, is run as before. A unit with only syntax errors is no longer UNKNOWN.
- `ATLAS_VERIFY_REJECT=drop` (default for new installs, #34): when the verifier rejects some claims of a unit, only
  those claims are dropped and the rest are kept as verified, instead of redoing the whole unit. The dropped claims and
  reasons are recorded in `units.jsonl`. The unit is still redone when the verifier did not list every kept claim as
  checked, when fewer than two thirds of the claims would remain, when the summary is wrong too, or when a name of the
  surface denominator would be lost. After a redo, only new and changed claims are verified again.
  Installs without the setting keep `redo`.
- `G-COVER` asks for an ADR (`scope:include`) when `plan units --include` leaves source files out, and the AI entry
  (`ai-knowledge/AGENTS.md`) says how many files were not investigated (#34).
- `plan units` asks large units for more claims (up to 40, by the number of live lines) instead of the fixed 5 to 15
  (#34: small headers got over 200 claims per 1,000 lines, the largest files fewer than 10).
- The default conventions of `plan units` tell the generator that assertions do nothing in builds that disable them,
  and to mark what only a comment says (#34; the most common reasons the verifier rejected claims on RocksDB).
- c-cpp Playbook: public member functions of C++ classes and fields of option structs can be counted in the surface
  denominator (#34, found on RocksDB). `API_CLASSES` and `OPTION_STRUCTS` choose the classes; `list-members` lists the
  candidates; `list-surface` says on stderr how many member functions are not counted when `API_CLASSES` is unset.
  Members are named `Class::member`, and the unit builder reads up to 40 lines of comment above a declaration.
- Surface units include the body of a function defined inside a class or header, not only its first line (#34: without
  the body, a unit could only say that `ShouldFlush` "returns bool"). Types stop at their opening brace.
- S0 pilot of #34 on RocksDB (`bench/s0-rocksdb/`, report in `docs/evaluations/2026-12-22-s0-rocksdb.md`).
- `atlas_run.py plan units` (#34) builds one unit definition per file from the plan's partitions and the
  configuration views (`tools/atlas_units.py`): each file is read in the first `--view` whose build includes it, and
  its `presence` is that configuration only. Dependencies come from `#include` (or `--graph`), cycles are cut
  deterministically, files over the token budget are split at declarations, and files left out are recorded with the
  reason in `01-plan/plan/units-report.json`. Hand-written definitions are kept.
- `units set-model` writes a unit's model and effort into its definition (#34), so a held unit redone with a larger
  model keeps its input fingerprint on later passes.
- The verifier is given the unit's configuration (#34): the view, presence, the lock entry and the lines that
  configuration does not compile, plus the reasons of the previous rejection. With `ATLAS_VERIFY_RECHECK=impact`
  (default for new installs) a pass on a unit with high-impact claims is confirmed by a second check of those claims.
- Surface denominators for the investigation workflow (#151): `atlas_run.py plan surface --view <config>` fixes the
  names that must each be described (public API, settings) in `01-plan/surface/<kind>.tsv`, from the Playbook's new
  optional `list-surface` or a `--list` file, and plans `surface` units of up to 20 names with their declarations and
  definitions. Stage 1 rejects a unit whose claims leave out or abbreviate a name, do not cite a line where it appears,
  or list more than six names in one claim, and hands the missing names to the retry. The final gate `G-SURFACE`
  fails for every name that no cited fact mentions unless an ADR drops it (`surface:<kind>/<name glob>` or
  `surface:<kind>@<path glob>`). The denominator can change only in an approved plan run, a name that disappears from
  it needs an ADR, and `start explore` / `start update` refuse to begin when the Playbook's listing of the current
  snapshot no longer matches it. `approve-plan` warns when a plan has no surface denominator. The c-cpp Playbook lists
  functions, function-like macros and, with `OPTION_ENUM`, the enumerators of an options enum.
- S0 pilot of #34 on mimalloc (`bench/s0-mimalloc/`, report in `docs/evaluations/2026-12-21-s0-mimalloc.md`):
  the investigation workflow ran end to end on 78 units (1,105 facts, 77 units verified), with the steps,
  the unit builder and a scorer that checks the knowledge against reference documents held out of the snapshot.
- On a redo, the generator gets the reason the last attempt failed: the stage-1 problems or the verifier's
  rejection. Stage-1 problems name the word that made a claim high-impact.
- TypeScript build-time constants in configuration views (#145): `tools/atlas_tsconst.py extract` reads one
  configuration's constants from the build settings (Vite `define`, webpack `DefinePlugin`, Bun `--define` in a
  `package.json` script, Angular `fileReplacements` and the replacing `environment.*.ts`, or `--define KEY=VALUE`),
  with the `path:line` each value came from. Values written as expressions go to `unknown`.
  `atlas_view.py ts-build` decides `if` conditions from literal comparisons and truth values only, and writes the
  braced branches that cannot run to the same `skipped.json` as C and C++, so `presence`, `G-PRESENCE` and
  `G-NEVER-BUILT` work unchanged. A file with a condition that depends on a constant but cannot be decided
  (an unknown value, a local of the same name, an unsupported expression, an unbraced branch) is UNKNOWN for that
  configuration, with the reason per line in `unknown.json`. The Angular Playbook gains DP-angular-typescript-5.
- Research recommendations 1, 4 and 5 adopted (#142, #12 D27): `atlas_run.py okf` writes the AI items as an
  Open Knowledge Format v0.3 bundle (`okf/`, `tools/atlas_okf.py`): one concept per item with `type`, `title`,
  `description`, `generated` (the item's last commit time), `sources` (cited ranges at the snapshot commit) and
  `x-codebase-atlas-*` keys. `verified` is written only for confirmed or corrected items (`human:` for people,
  `process:` for bots); unreviewed and stale items are `status: draft`, and disputed items are left out. The
  canonical items and ledger do not change. `tools/atlas_ab_openwiki.py` runs OpenWiki as an A/B arm (#30).
  `docs/optional-tools.md` describes codebase-memory-mcp and Serena as optional MCP servers for the worker; neither
  is required, and citations and denominators still come from configuration views, clangd and graphify.
- C / C++ Playbook (#141): `playbooks/c-cpp/` counts build targets (CMake `add_library` / `add_executable`
  against the targets in a configuration's `compile_commands.json`), the public API (functions in the public
  headers against declarations carrying the export macro), external headers (`#include <...>` against includes
  with no file of that name in the snapshot) and translation units (`tu`, equal to the configuration view's count),
  each with a `*-diff` of the two paths. The counts and twelve pitfalls (unity builds, one file compiled by several
  targets, targets named in `foreach`, macro-guarding parentheses, inline functions and C++ operators without the
  export macro) were measured on mimalloc in two configurations and the public header count was cross-checked
  against clang's AST. It uses bash, awk, grep, sed and find only and does not evaluate `#if`; per-configuration
  differences stay with the configuration views (DP-c-cpp-1).
- Usage metrics per call (#18): every generator and verifier call in `runs/<run>/units.jsonl` now carries
  `metrics` in a fixed shape (input, cache creation, cache read and output tokens, `duration_ms`,
  `duration_api_ms`, `num_turns`, and whether usage came back at all), taken from the `claude -p` result.
  `units report` adds totals per phase, the cache hit ratio and the averages per generated unit, so prompt
  caching can be checked and a larger run can be estimated from a measured one. Older records are read from
  their raw `usage`.
- Install into the target repository (#12 D22, #65, revises D16/D18/D21): `atlas_run.py init <target> <name>`
  now installs codebase-atlas into the target repository instead of creating a separate `<source>-atlas/`
  repository. It creates the mainline `atlas/<name>` in the target, puts a copy of the tools (and the chosen
  Playbook) with `VERSION` and `MANIFEST.sha256` in `codebase-atlas/tool/`, the configuration (no machine
  paths; `ATLAS_SOURCE_BRANCH` names the branch to take new code from) and the skeleton in `codebase-atlas/`,
  and commits them as `atlas: init <name>`. The canonical knowledge stays in the target repository;
  codebase-atlas itself keeps nothing specific to a target (`/codebase-atlas/` is ignored and
  `tests/test_no_target_data.py` fails on investigation outputs). `upgrade-tool` replaces the tool copy on the
  mainline, `sync` merges the target's branch into the mainline (`atlas: sync <branch>`). The snapshot is the
  last commit outside `codebase-atlas/`; the generator, the verifier and Playbook counts read a read-only
  export of that commit without `codebase-atlas/` (kept under the git common directory and shared by
  shards), never the working tree or earlier outputs. The gate checks the tool copy against its manifest and
  fails a run branch that changes files outside `codebase-atlas/`; `check-mainline` starts at `atlas: init` and
  allows `sync` merges and `codebase-atlas/{review,queue,tool}/`. Running against a codebase-atlas checkout is
  refused. The analysis container mounts the target read-only by default and read-write with
  `ATLAS_TARGET_MODE=rw` for this workflow.
- Bundle placement (#12 D21): the AI bundle stays only in the investigation repository. `ai-knowledge/AGENTS.md`
  (snapshot, item count, how to use review states, partition table of contents) is generated whenever items
  are written. `atlas_run.py pointer` prints the few lines to paste into the target's entry file (bundle location
  from `ATLAS_BUNDLE_LOCATION` and how to use it, no snapshot, so it is pasted once); `pointer --check` reads a
  target entry file and fails when the lines are missing or outdated, without writing.
- High-impact claims and investigation rules (#47, #48): claims may carry `impact` (universal, unique,
  absence, boundary) and `scope`; claims that match fixed words are treated as high-impact even without it.
  The first-stage check sends back a high-impact claim without a scope, items and human chapters show it,
  the milestone gate fails on a high-impact fact without a scope and the finish gate on one whose unit the
  verifier has not passed (G-INDEP, also with `ATLAS_VERIFY=optional`). Investigation rules live in
  `docs/investigation/rules.md` as IV-N (IV-1 is this rule) and are numbered with `./next-id.sh IV`, which
  fails closed when the ledger cannot be read; `init` writes `review/lessons.md` for LL-N lessons.
- Review status ledger (#38, #25, #24, #26): `atlas_run.py review` keeps the human review states in
  `review/status.review.jsonl` (the only source of truth; items keep only `units:` and their state is
  composed when shown, in `review/states.json` and `review/states.md`, with disputed items withheld from AI
  use). `review record` appends a human statement with the evidence hash and item versions measured by the
  script; `review check` (also run by the investigation gate) validates the shape, the content-derived
  `statement_id`, that every statement of the base commit is still there (an unreadable base fails), the
  allowed transitions and that bots and generators only write unreviewed or stale. The evidence hash compares
  the cited range as tokens without the licence header, comments and whitespace, follows lines that moved,
  falls back to the declaration line and reports evidence that is gone; presence is part of it. `review audit`
  marks regenerated units unreviewed (pointing to the previous review), changed evidence stale, expires only
  interface and operation units, and cascades disputes to units built on them. `review map` maps a diff's
  lines to the units to review, one hop of referrers with `--graph`, and lists new files separately.
- Human knowledge, ADR and Playbook for the investigation workflow (#42, #44, #45): `human-knowledge/` is
  projected from the fact ledger by `tools/atlas_human.py` (entry, overview, one chapter per partition,
  domain, behaviour, boundaries, configuration differences) every time items are written or shards are merged,
  and by `atlas_run.py human render`; hand notes go in `human-knowledge/notes/`. The gate fails on a missing or
  hand-edited chapter, an empty diagram, a fact that is not in the ledger, and on G-AIK-COVER in both
  directions. `init` writes `00-setup/decisions.md`; `finish` records the denominator (configurations,
  partitions, units) in `runs/<run>/denominator.json` and the finish gate fails when an item dropped since the
  previous merged run is not named in an ADR's "分母から外す" line. `init --playbook` selects a Playbook; its
  `gate-snippets.sh` is called the same way as in the spec workflow and the run records its name, content hash
  and `ep`/`bnd`/`mod` counts.
- Investigation plan (#41, #21, #22, #20): `atlas_run.py plan` keeps one machine-readable plan
  (`01-plan/plan/model.json`: partitions, hypothesised partition edges, milestones M0-M4, thresholds, budget
  shares, viewpoint priorities, units) and generates `work-plan.md`, `roadmap.md` and the plan-review
  `plan/overview.md` from it; the gate fails when they drift or the unit list differs from `01-plan/units/`.
  `plan sample` picks reading samples per partition deterministically (PageRank within the partition, entry
  candidates from the Playbook, recent churn, sparse files, seeded random; shared base files in their own
  stratum). The partition dependency map is the code graph's file edges summed by partition, folded above
  30 nodes / 60 edges with the omitted count, in fixed order with escaped labels. `plan measure` measures the
  mid-course conditions (Reflexion-style mismatch, failure rate per stratum, budget ratio, stall in M0/M1,
  recent failure rate) and appends them to `plan/checkpoints.jsonl` (exit 1 to revise, 5 to stop).
- Investigation gates, verifier and secret scanning (#16, #37, #27): `ask --unit-file` runs a first-stage
  check (schema, cited ranges exist and were given, no citation of branches the configuration skips) and
  never sends failing units to the verifier; after `ATLAS_MAX_TRIES` failures or the same error twice the
  unit is held and queued. `verify` is the verifier: only units that passed the first stage, reading only the
  target and the configuration view, never the investigation repository. `gate milestone|finish|resume` is
  the two-layer investigation gate (IDs and references, every fact's evidence re-read at the current
  snapshot, presence, entry size, secrets in the bundle; at finish also every planned unit done and verified
  or held, and no open decisions), run first by `milestone`, `finish` and `resume`. Contexts are scanned with
  gitleaks and secrets are redacted on the same line before sending; a missing scanner stops the call. The
  analysis container now pins gitleaks (`GITLEAKS_VERSION`) and `atlas-verify-tools` probes it.
- Unit processing for the investigation workflow (#14, #15, #17): `atlas_run.py ask --unit-file <spec.json>`
  builds the unit's context in a fixed order (a stable prefix of conventions, frozen glossary, procedure and
  output schema passed with `--append-system-prompt-file`, then the unit body with numbered source excerpts
  cut at a declaration boundary when over budget), computes an input fingerprint (prefix, body, presence,
  the unit's configurations from the lock, dependency outputs, model, generator version) and skips the unit
  when it matches the last done record. Claude returns only structured content (`--json-schema`); the
  script rejects missing or schema-violating output and references outside the given excerpt (exit 4), and
  assembles the fact ledger and the AI item with its front-matter. `units order` groups units with the same
  prefix so the prompt cache stays warm. New module `tools/atlas_unit.py`.
- Item IDs for the investigation workflow (#43): `atlas_run.py id` makes `<kind>-<partition>-<hash>` IDs from
  the kind, the stable partition name and a key, so regenerated and parallel shards keep the same IDs and do
  not collide; `atlas_run.py check-ids` finds malformed and duplicate IDs and unresolved `derived-from`,
  `units`, `[[ID]]` and review-ledger references. `ai-knowledge/index.json` now carries each item's `id` and
  `type`.
- Investigation runner, run records and resume (#50, #51, #19): `ask --unit` records each unit's estimated
  cost, tokens, context hash and input fingerprint in `runs/<run>/units.jsonl` and does not redo finished
  units; usage limits and capacity errors that outlast the configured wait pause the run (exit 75) after
  discarding partial output, while authentication and billing refusals stop it (exit 3); `resume` continues
  the one open run after the usage-limit reset time or a fixed interval, runs the gate first and lists
  unfinished units; `units pending` and `units report` show progress and usage; `queue add|resolve|list`
  keeps the decision and verification queues append-only in `queue/*.jsonl` and renders the same list from
  the same records. Shards write their unit records and queue entries under `shards/<shard>/`.
- Investigation runner `tools/atlas_run.py` (#49), the entry point of the codebase investigation workflow:
  `init` creates `<source>-atlas/` next to the target (mainline `atlas/<name>`) and opens the first setup
  branch; `start` cuts `run/<name>/<kind>-<date>-<sha7>` from the mainline and records the snapshot, the
  configuration lock, the plan, tool versions and the model; `approve-plan` records the reviewer's approval
  of `01-plan/plan.md`; `milestone`/`finish` merge into the mainline with merge commits after the
  investigation gate; `check-mainline` finds direct commits outside `review/`; `shard add`/`shard merge` give
  each shard a git worktree and assemble the fact ledger and `ai-knowledge/index.json` deterministically;
  `ask` calls Claude Code non-interactively from an empty working directory with read-only tools and refuses
  folders that contain `.claude/` or `.mcp.json`. `tests/test_stdlib_only.py` checks that `tools/` and
  `scripts/` import only the standard library.
- Published analysis image (#12 D20): `.github/workflows/publish-image.yml` builds `.devcontainer/Dockerfile` on
  `main`, runs `atlas-verify-tools` and pushes `ghcr.io/sun-flat-yamada/codebase-atlas-analysis` (`latest` and
  `sha-<7>`), only while the repository is public so it stays free. `compose.yaml` reuses its layers with
  `cache_from`, so a first build is shorter when the image can be pulled.
- Analysis DevContainer (`.devcontainer/`): clang 18 tools (clangd, clang-tidy, pp-trace, clang-check), bear,
  CMake, Ninja, unifdef, universal-ctags, Node.js, TypeScript and typescript-language-server, uv and graphify at
  `GRAPHIFY_TESTED_REF`, all pinned. The target code is mounted read-only inside a writable work folder, so
  `init.sh` and `atlas_graph.py` run as is. `atlas-verify-tools` checks the tools and a two-configuration
  preprocessor probe; CI builds the image and runs it. Guide: `docs/analysis-devcontainer.md`.
- Research record `docs/research/2026-12-knowledge-from-code.md` (knowledge formats, structural indexes,
  wiki generation, diff updates, evaluation, conditional compilation, scale) and an index for future research
  records in `docs/research/README.md`.
- Design proposals (not yet implemented): `docs/designs/knowledge-atlas-method.md` (two knowledge outputs, for
  AI and for people, from the same evidence), `docs/designs/configuration-views.md` (per-configuration views
  for heavily `#ifdef`-ed C/C++), `docs/designs/scale-and-autonomous-run.md` (1M to 8M lines, unattended
  runs that do not stop) and `docs/designs/review-status-and-audit.md` (generated knowledge enters the bundle
  automatically once automatic checks pass; humans record a VEX-style review status per human-readable unit,
  shown wherever the knowledge is used, during change development and in team-wide review campaigns; periodic
  audits find stale knowledge and regenerate it) and `docs/designs/planned-exploration.md` (sample the code by
  viewpoint and partition, draft a research plan with overview diagrams for a person to review, then run with
  milestones and checkpoints that re-plan, keeping the overall structure and the individual units in step).
  Codebase investigation is a separate workflow (`docs/designs/investigation-workflow.md`) with its own entry
  point, repository, rules and two-layer gates, so the existing spec-generation pipeline, `gates.sh` and the
  GP/SB rules stay unchanged. Each analysis run starts on its own branch in that investigation repository;
  generation uses cloud Claude plans (Enterprise, Team or Pro) and needs no local LLM, and confidential code
  only goes to Team, Enterprise or the commercial API.
- Playbook `angular-typescript` for Angular SPAs (Angular CLI 6+ and Nx, NgModule and standalone): screens from
  the route definitions (`component`, `loadComponent`, `loadChildren`) cross-checked against components no
  template embeds, REST calls (`HttpClient`, URL-taking wrappers, `httpResource`) by two paths, workspace
  projects including Nx's string entries, and identifiers for G-IDENT. Measured on RealWorld (Angular 12, 17, 21)
  and angular-spotify (Angular 12, Nx).

### Changed

- Human chapters write each fact with its evidence once, in the partition chapter, split into pages of about 40 KB; the other chapters link
  to it, and `03`–`05` keep the diagrams and show where the facts of each kind are (#256). On 9,344 lines the chapters shrank from 605 KB to
  459 KB. After `upgrade-tool`, run `human render` once in a run.

### Fixed

- A claim that names the TypeScript type `never` (or any code in backticks) is no longer taken for an absolute statement. A unit was held
  because the generator could not satisfy the demand for a scope (#253).
- `start explore`, `start update` and `start audit` remove the facts and items of units that left the approved plan, and record them in
  `runs/<run>/retired.json` (#247). An update could not finish after an investigated file was deleted, renamed or split differently.
- After `sync` moves lines, a plan run can finish before the affected units are regenerated, and a paused update run can `resume`
  (#245). Both used to stop on stale evidence, while `start update` asked for the plan first. Setup runs, plan runs and `resume`
  now only report facts carried over unchanged from the mainline whose cited code has moved; facts the run changed, and any `finish` or `milestone` of a run
  that makes knowledge, are checked as before.
- `atlas_run.py start` writes the snapshot copy of the source. After `sync`, a target without a Playbook had none, so rebuilding
  the graph failed and the plan went on with the old one.
- `bench/s0-rocksdb/run_units.sh` stops at once when authentication or billing is refused (exit 3), does not retry input or
  environment errors, and ends with 1 and the list when units were left. It used to end with 0 and `DONE`.
- `atlas_view.py` reads builds that pass `-Xclang -falloc-token-mode=...` (current Chromium) with an older pp-trace again (#34).
  Since #226 every such translation unit was UNKNOWN. The flag does not change any macro in clang 24.
- `atlas_view.py` keeps `-Xclang -D...` and expands `@response` files; a response file it cannot read makes the TU unknown (#226).
- Projections and the knowledge index show in which configurations a claim holds, also when the code is the same in all of them
  (#228), and the index carries titles and source files (#229).
  After `upgrade-tool`, run `human render` (and `deliver render`) once and commit it, because the generated wording changes.
  A `presence.json` made before this version may not name every configuration it covers; then the condition stays as before until
  `atlas_view.py presence` rebuilds it.
- A claim whose evidence is only comments gets the prefix 「コメントでは、」 (#230). `#include` relations are added by the tool (#231).
- `ask --redo` on unchanged sources shows the earlier output, and reports ranges no longer cited (#232).
- `atlas_view.py` (#34): headers found through a relative `-I` (as GN writes them) are resolved against the entry's
  `directory` instead of being silently left out. A translation unit is UNKNOWN when pp-trace reports an unknown flag, even
  though it exits 0; its branches used to be recorded as if the flag had been given.
- c-cpp Playbook (#34): a C++20 `requires` clause is no longer listed as a member function named `requires`, and members
  after `requires (A) && (B)` are no longer lost. `survey scan` no longer counts `BUILDFLAG` itself as a condition macro.
- Text input and output no longer depend on the operating system (#205): child process output and files are read as UTF-8,
  files are written with LF, and every tool reads and prints UTF-8, so `atlas_view.py presence > presence.json` works on a console
  that uses another encoding. `tests/test_text_io.py` checks this for `tools/`, `scripts/` and `bench/`.
- `atlas_ab.py` (#208): an arm whose `cmd` or `env` changed is run again instead of reusing the old answers, and `report`
  leaves out records of the old definition (records without `arm_sha256`, from before this change, are never reused).
  After going back to an old definition, `report --arms` picks the records of the current one.
  Differences compare only the questions both arms answered, with the number of pairs. Output that is not
  UTF-8 is replaced instead of stopping the run. The measurement report now says how weak the 20% guide is.
- Values in Markdown tables (#209): `\|` in a value no longer splits the row, and `<T>` in `std::vector<T>` no longer disappears.
- Analysis container (#216): the egress proxy no longer matches a destination given as an IP address by its reverse DNS name
  (`dstdomain -n`), and `atlas-check-egress` checks that such a destination is refused.
- The configuration chapter of the human bundle (#219) no longer counts `!cfg-a` as a fact that applies in `cfg-a`; it counts it in the
  others. Design documents name the current files (`units.jsonl`, `review/audit/`) and generator version.
- c-cpp Playbook: `ep`, `list-ep` and `list-surface` no longer lose the declarations that follow a function whose head is
  written on both sides of an `#if` (everything after it in the file was dropped), a raw string literal, or a digit
  separator such as `1'000` (#204). On the recorded snapshots, mimalloc is unchanged and RocksDB gains one definition in `list-surface`.
- Configuration views no longer miss conditions or call live code dead:
  - `presence.json` has `unbuilt` (#200): files that only some configurations build, such as `posix.c` and `win.c`, and
    headers that only some of them read. `G-PRESENCE` refuses a fact about such a file with no presence, with `all`, or with
    a configuration that does not build it. A `presence.json` without the field is read as before; rebuild it to get the check.
    Files are compared among configurations of the same kind (`kinds`: C/C++ or TypeScript), and headers that a configuration with a
    failed translation unit did not read are UNKNOWN, not "not built".
  - Angular (#201): a configuration without `fileReplacements` now reads the files that other configurations replace, so a
    multi-project workspace no longer gets an empty table. A configuration's own list replaces the one in `options`, as in the
    Angular CLI. `targets` is read as well as `architect`.
  - A key followed by a spread (`{ A: 'false', ...overrides }`) is undecided (#202); its branches used to be called dead.
  - `ts-build` reads `src/build/` and the like (#203). `dist`, `build`, `out` and `coverage` are left out only at the root or next to
    `package.json`, `angular.json` or (outside `src/`) `tsconfig.json`; they are named on stderr, listed in `unbuilt.txt`, and `--read-dir` reads them.
  - `atlas_clangd.py index` (#215) exits 1 and names the translation units that clangd-indexer could not process (it used
    to report a partial index as complete), and a failed run keeps the previous index.
- Review, audit and context fixes from the same re-check:
  - A truncated context ends at a declaration boundary instead of inside a function (#196). Units whose context is
    truncated are reported as outdated once.
  - A file whose diff has no lines (`Binary files … differ`, `GIT binary patch`) now brings up the units that use it as
    evidence, in `review map` and `units worklist` (#197).
  - A second `review audit` on the same day writes `<date>-2.md` when it finds something new, and keeps the first report (#207).
  - `ops add`, `ops verify`, `review record` and the gates refuse dates that do not exist (`2026-02-31`), and so do campaign
    plans (#210). The gate names the line; `ops verify` and `ops retire` can repair a record that an older version accepted.
  - A unit that a person confirmed after an input was disputed is no longer set back to stale by every audit (#217). "After"
    means both by time and by the order in the ledger, so a dispute imported later still counts.
- Investigation runner fixes from the re-check of the changes made between 2026-12-18 and 2026-12-21:
  - Results are committed even when the `.gitignore` of the target matches them (#213). `codebase-atlas/.gitignore` now
    starts with `!*`; `upgrade-tool` and the next `start` repair older installs on the mainline when no run is open (files that the
    tool did not write, such as `.env`, stay ignored and are named), and `init` stops when the whole folder is ignored.
  - A failed or paused `ask --unit-file` keeps uncommitted edits under `codebase-atlas/`, and `resume` puts them in `git stash` instead
    of deleting them (#206).
  - When Claude Code cannot produce output that fits the schema (`error_max_structured_output_retries`), only that unit is
    retried and then held. The run no longer stops as if the provider had refused it (#211). `verify` pauses, and holds the unit after
    `ATLAS_MAX_TRIES` answers without a usable verdict.
  - Adding an item after a review was recorded no longer fails `review check` and `milestone` (#212). `review/states.json`
    exists from `init`, and `milestone` and `finish` refresh it. When only such generated files conflict, they are made again.
  - The output of a lower unit comes from the latest run by start time, not by folder name (#198).
  - JSON Lines records and the output of Claude Code are split on newlines only, so U+2028 in a text no longer breaks them (#199).
  - `G-COVER` also counts files in the languages that hand-written units read, not only C and C++ (#214).
    An existing hand-written plan can now report files that no unit reads.
  - `shard merge` checks every conflict before it writes, so a conflict leaves the working tree clean (#218).
- When two runs started in the same second, the final gate could compare the denominator with the older one and miss
  a name that disappeared (#151). Ties are now settled by the order in which the runs entered the history.
- `G-COVER` does not count a file as covered when only a `surface` unit reads excerpts of it (#151).
- The c-cpp Playbook no longer reports the variables after `DESTINATION` in `install(FILES …)` as undecidable headers.
- The c-cpp Playbook reads every `install(FILES …)` when several commands share one line.
- Evidence, configuration view and Playbook fixes from the re-check of merged changes (#181):
  - Evidence hashes (#158): comments on preprocessor lines, `#` comments without a space before them (Python, CMake, GN) and
    ranges that start inside a block comment no longer change the hash; `//` inside macro strings does. Reviews recorded
    with the old hashes stay valid.
  - With `ATLAS_HASH_DEFINITIONS=on`, definitions are also found in multi-level and `-I` headers, in types with the brace on the
    next line, `using`, and TypeScript `interface` / `type` (#177). Confirmed units that refer to a macro or type go stale once at
    the next audit.
  - A definition that became shorter at the end of a file is reported as changed, not gone (#167).
  - `review map` reads paths with spaces, quotes and non-ASCII characters, and reports both reasons for a file that was renamed
    and edited (#166).
  - A header that a failed translation unit reads, or would have read through `#include`, is UNKNOWN even when another unit
    read it, and blanking keeps the bytes of non-UTF-8 files, including UTF-16 with a BOM (#168).
  - TypeScript views (#179): JSX text no longer breaks the tokenizer, renamed imports are followed, namespace imports,
    constants shadowed by a parameter or local, and brace-less branches that span lines are UNKNOWN, and files without
    dead lines are part of the materialized view.
  - C / C++ Playbook (#180): function templates and headers installed through `${CMAKE_CURRENT_SOURCE_DIR}` count as public API;
    headers behind variables that cannot be expanded are listed on stderr.
- Report, projection and documentation fixes from the re-check of merged changes (#181):
  - `units report` averages only the calls of the units it divides by, and adds the estimated cost and cache hit ratio per
    unit (#157).
  - `review campaign record` stops when the code behind a unit or its text changed after the campaign was planned;
    `--rechecked` records it after a second look. A two-reviewer unit is done only when both saw the same version (#171).
  - Playbook entry lists ignore paths that leave the target through `..` or a symlink, and `run.json` / `denominator.json`
    keep the `PLAYBOOK_*` settings next to the counts (#161).
  - `SKILL.md` descriptions are quoted (#169), `items_sha256` in a delivery's `baseline.json` covers the item files, not only
    their IDs (#170), and Structurizr identifiers no longer collide for names that differ in case, symbols or
    non-ASCII characters (#173). After `upgrade-tool`, run `human` once, and `skills` and `deliver render` if you use them.
  - Status tables in `docs/designs/` match what is implemented (#176).
- Gate and ledger fixes from the re-check of merged changes (#181):
  - A unit finished in an earlier run counts as unfinished once the code or view it reads has changed (#172): `units
    pending`, `resume`, the worklist and the finish gate now share one answer, and `plan measure` uses the latest state (#155).
  - `G-COVER` (#155): with `ATLAS_PLAN_COVERAGE=on` (new installs), finishing fails for source files that no unit reads and
    nobody left out. Leave a file out with `file:<path or glob>` in an ADR. Older installs can add the line.
  - `G-PRESENCE` rejects unknown configuration names, any spelling of `all`, and a configuration in which none of the cited
    lines are built; `finish` asks for `presence.json` when there are several configurations. `G-NEVER-BUILT` no longer
    accepts a citation that merely contains the dead range (#178).
  - A view built from another snapshot is refused, and machines without views (CI) check view evidence by rebuilding it from
    the snapshot and `presence.json` (#163). `atlas_view.py` copies bytes, so views of
    non-UTF-8 files match it (#168).
  - Reviews no longer go stale when only a fact's ID changes; quoted front-matter values keep `#` and `,`; items may be
    derived from human facts (`FH-`) (#152).
  - Unit definitions are checked at every milestone, and the impact recorded downstream includes the implied kinds (#162).
  - Reopened decisions carry their new choices, a unit held again is queued again, table cells survive `\|`, and queue
    commits are made only on run and shard branches (#165).
  - `ops verify` and `ops retire` refuse to write on the mainline, and old versions of a human fact no longer need a living
    target (#175).
- Isolation and safety fixes from the re-check of merged changes (#181):
  - `resume` no longer discards uncommitted work outside the run (#164): it stops when the target's files or another
    branch have uncommitted changes, and only clears half-written files under `codebase-atlas/` on the run's branch.
    With `ATLAS_VERIFY=optional`, a unit with high-impact claims counts as finished only once verified, as the gate does.
  - The verifier and `ask --prompt-file` can read only the folders they are given (#153). A bare
    `--allowedTools Read,Grep,Glob` allowed any path; the rules now carry the path (`Read(//<dir>/**)`). Files with
    secrets are read from a redacted copy of the snapshot. The target's own `.gitleaks.toml`, `.gitleaksignore` and
    `gitleaks:allow` comments no longer switch the scan off.
  - Calls to `claude -p` load no user or project settings and no MCP servers, and each shard has its own working
    directory (#154).
  - Diffs never run the target's `diff.external` or `textconv` commands, new installs keep its filters off
    `codebase-atlas/` (`upgrade-tool` prints the line to add to an existing one), and a `.claude` symlink is left out of the snapshot (#160).
  - `check-mainline` finds the install commit by content instead of its subject (`init` now writes `ATLAS_INSTALL`), checks that reviewed unit IDs exist
    and that projections committed with a review match the ledger; `review check` on the mainline checks its history (#159).
  - `ci-templates/github/atlas-pr-review.yml` gives each job only the permissions it needs, records the merged commit
    as the basis, reads review bodies, and refuses lines written before the merged head was pushed unless the same person confirmed again (#174). Copy the
    template again to get this.
- A rejected output is no longer verified again until it is redone (#34): in S0 two wrong units passed on a re-roll.
  Rejection reasons are kept up to 2,000 characters instead of 500, and a redo shows the previous output so that only
  the rejected claims change. A verdict that contradicts its own problem list is treated as a verifier failure.
- `plan sync-units` and `approve-plan` refuse a unit that reads one configuration view but claims a wider `presence`
  (#34). Existing definitions need `presence` set to the `view` (or `plan units --force`).
- `units pending --plan` accepts the folder of unit definitions; a run can be started again on the same day after an
  abandoned or merged one (`-2` is appended); a `finish` that fails its gate leaves no commit; `upgrade-tool` reports
  and records the version with its commit (`0.1.0+<commit>`); `verify` in a shard writes only inside the shard (#34).
- An ADR sentence that merely mentions 「分母から外す」 (for example in its decision line) is no longer read as a
  malformed list of dropped items; only the `**分母から外す**:` line is (#151).
- Found on the mimalloc S0 pilot (#34): `G-NEVER-BUILT` is checked only when a knowledge run (explore, update,
  audit) finishes; units read the view at the same place `atlas_view.py build --materialize` writes it;
  `units order` puts dependencies first; graphify no longer calls an LLM unless `GRAPHIFY_BACKEND` is set, and a
  snapshot inside `.git/` is not taken for a work tree; a materialized view holds every file the configuration
  reads; excerpts mark the lines the configuration skips, and a reference made only of such lines is invalid;
  an output with no claims is invalid; verifier outcomes are committed at once.
- Mixed encodings in the investigation workflow (#93): target files are now read per file and, when a file mixes
  encodings, per line. A BOM selects UTF-8, UTF-16 or UTF-32; UTF-16 without a BOM is recognised when it is mostly
  ASCII or every newline has the two-byte form; the new setting `ATLAS_SOURCE_ENCODING_MAP` (`'glob=encoding'`,
  first match, `**/` for any directories) fixes the encoding of chosen paths; a file that UTF-8 reads only in part
  (or that no encoding reads as a whole) is read line by line, UTF-8 first, and only lines that none can read are
  replaced. `review map --head` diffs with `--text`, and a `Binary files ... differ` entry is reviewed as a whole file.
  Evidence on a replaced line is refused by the first-stage check and by the gate, with the setting to change.
  `atlas_run.py encodings` counts the snapshot's files by encoding and lists the files that fall back to replacement
  with the encodings that would read them. `ATLAS_SOURCE_ENCODINGS` now refuses encodings that are not
  ASCII-compatible. Lines that UTF-8 reads keep their text and hashes (except UTF-8 files with a NUL in every other
  byte, now read as UTF-16); a recorded fact whose evidence sits on a
  line that was replaced before is now rebuilt (once the setting reads it) or stopped by the gate.
- Source text in the investigation workflow (#85): unit contexts, evidence hashes, the gate, `check-unit` and
  the review evidence hash read target files through one decoder. It strips a BOM, tries UTF-8 and then the
  encodings in the new setting `ATLAS_SOURCE_ENCODINGS` strictly (empty by default; `'euc_jp cp932'` for Japanese
  legacy code, in that order), and falls back to UTF-8 with replacement. An unknown encoding name stops the
  runner. Lines are split only on `\n` (a trailing `\r` is removed), so files with form feeds or other characters
  that `str.splitlines()` treats as line breaks keep the line numbers that editors and Claude Code's Read report.
  Git output and `review map --diff` no longer fail on non-UTF-8 lines. Evidence recorded earlier changes hash for
  files with a BOM on line 1, such characters inside lines, a lone `\r` line end, or (once the setting is used)
  legacy encodings: those facts are rebuilt and those reviews become stale.
- Evidence hash (#24): comments are now told apart by file type. Python, shell, CMake, GN and similar files
  drop `#` comments and keep `//` (floor division and other code, which was dropped before, so a change there
  went unnoticed). C-family files keep preprocessor lines as code as before, and unknown formats such as JSON
  drop nothing. Following a moved range compares only lines that match its first declaration line, so large
  files no longer cost a full rescan per reference. Evidence hashes of files that are not C-family change once.
- Investigation runner safety and caching (#15, #16, #17, #19, #27, #37, #50, #51): with `--unit-file`, the
  generator answers from the assembled, redacted context only, with no tools (`--tools ""`) and no `--add-dir`, so
  it can no longer read unredacted source. A unit that finishes is committed at once, so a later unit that stops
  and discards its partial work no longer erases earlier finished units. `claude -p` now runs in the same empty
  directory every time (under the git common directory) with `--exclude-dynamic-system-prompt-sections` and with
  CLAUDE.md, auto memory, git instructions and bundled skills turned off, so the prompt prefix stays the same and
  prompt caching works.
- Review ledger on the mainline (#25): `check-mainline` (also run before `start`, `milestone` and `finish`) now
  checks every mainline commit that changes `review/status.review.jsonl` against the previous mainline commit,
  so a statement rewritten or removed by a direct commit on the mainline is caught. Before, the review check on
  the mainline compared the ledger with `HEAD`, which already contained the rewrite.
- Target repository safety and size (#65): the runner calls git with `core.hooksPath` set to the null device and
  `core.fsmonitor=false`, so hooks or monitors configured in the target (for example husky) do not run on the
  runner's commits and diffs. The source snapshot export leaves out `.claude/` and `.mcp.json` at any depth, so a
  target that commits them is read instead of refused. Shard worktrees check out only `codebase-atlas/`
  (sparse checkout), so each shard no longer copies the whole target.
- Playbooks in the investigation workflow (#21): `list-ep` output that is tab-separated (kind, name,
  `path:line`, as in 9 of the 11 Playbooks) now yields the entry files for sampling; each line takes its first
  field that points to an existing file. Values that Playbooks read from the spec workflow's
  `00-ingestion/gate-config.env` (such as `SCAN_EXCLUDE`) are passed from `atlas.config.env` as
  `PLAYBOOK_<NAME>` environment variables, since the investigation folder has no such file.
- Unit graph and dependency fingerprint (#14, #43): the fingerprint of a unit now hashes only the part of each
  lower unit's output that it relies on (title, summary and the shape of high-impact claims: kind, scope and
  where the evidence is), so rewording a lower unit's claims no longer regenerates the units above it.
  `plan sync-units` reports dependency cycles, unknown `depends_on` targets and partition names that item IDs
  cannot use (exit 1), and `approve-plan` refuses a plan with such units, instead of the run stopping later with
  "not finished yet" on both sides of a cycle or after a paid generation. Plan and unit input errors now print
  one `ERROR:` line instead of a traceback.
- Configuration views by name (#15): a unit definition names its configuration view with `view` (a
  configuration name), resolved to `<git common dir>/atlas-work/views/<name>/` on the machine that runs it. The
  fact ledger records only the name, so no machine path is committed, and the gate reports a missing view on
  another machine separately from fabricated evidence. The older absolute `view_root` still works.
- Verification state is visible (#16): when the verifier passes a unit, `verify` sets `verified.gp16: true` in
  the AI item's front matter (it stayed `false` before) and rebuilds the human-facing chapters, where high-impact
  claims now say whether they are still unverified or independently verified. The item version used by the review
  ledger ignores the `gp16` flag, so the flip does not undo a human confirmation.
- `presence: all` and ADR examples (#42, #44): the human chapter on configurations no longer lists facts with
  `presence: all` as a condition of their own (counted as zero for every configuration); it reports how many
  facts hold in every configuration. `adr_drops` skips fenced code blocks, so an example "分母から外す" line in
  `decisions.md` no longer excuses a real drop of the denominator.
- Measurement and record order (#20): unit records from several runs are now read in the order they were written
  (by time), not by run folder name, so an `update-…` run no longer overrides a later `explore-…` run's state.
  `plan measure` computes progress and spending over all runs, so a resumed or update run no longer looks over
  budget; it also reports `stuck_rates` (units whose last attempt in this run failed), and the stop condition now
  counts verifier rejections as well as generation failures.
- Domain diagram syntax (#22): the `classDiagram` for the domain model no longer uses flowchart character references
  (`#quot;` and similar), which class diagrams do not expand; quotes, brackets, colons and similar characters in
  names and relation labels are replaced with full-width ones. A relation without a label no longer leaves a
  dangling ` : `, and the "not decided yet" placeholder is a labelled class like the others.
- Documentation (#40, #46): `planned-exploration.md` no longer says configuration views, indexes and the code graph
  are built while the plan review waits; they are plan inputs and are built before the plan. The help of
  `atlas_graph.py crosscheck` and `edge-gap`, and the workflow design, now say these two read the spec workflow's
  `code-graph.md` and are not used by the investigation workflow.
- Partition IDs (#23): default partitions whose directory names normalize to the same ID (`foo_bar/` and
  `foo-bar/`, `Net/` and `net/`) get a short hash of the directory appended, so item IDs and shard names no
  longer collide; `plan check` also reports duplicate partition IDs in a hand-edited model.
- Pointer reaching Claude Code (#13): `pointer --check` can be given several times, and when it checks an
  `AGENTS.md` next to a `CLAUDE.md` or `.claude/CLAUDE.md` that neither has the pointer nor imports `@AGENTS.md`,
  it reports that Claude Code will not see the pointer (Claude Code reads `AGENTS.md` by default only when there
  is no `CLAUDE.md`) and exits 1.
- Secret handling (#27): redaction replaces a secret only on the line the scanner reported (and the whole text
  only when it is not found there), so a short fragment no longer rewrites unrelated identifiers. The milestone
  gate now scans every committed file in the investigation folder except the tool copy and work folders, adding
  `runs/`, `queue/`, `01-plan/` and `review/`; with gitleaks it scans a copy of those files in one `gitleaks dir`
  call instead of starting the scanner once per file.
- `resume` lists the right units (#51): units that already passed the verifier are no longer listed as pending,
  planned units that were never started are listed, and each line says whether the unit needs `generate` or
  `verify` next (the same rule as `units pending`).
- Queue fixes (#50): `queue list` escapes `|` and line breaks in table cells, so a subject like
  `int | null` no longer breaks the table. `queue add` for an item that was already resolved appends a
  `reopen` event and prints `reopened <id>` instead of `exists <id>`; resolve and reopen events are applied in
  time order. On a run branch, `queue add` and `queue resolve` commit the queue file at once, so discarding a
  half-written unit no longer drops queue entries.
- `review map` diffs (#26): changed lines are read from the hunk body (removed lines, and the neighbours of pure
  insertions), so a normal `git diff` with three context lines no longer flags evidence that only sits next to a
  change, and a removed line starting with `-- ` is no longer taken for a file header. Renamed files are reported
  as "移動" for the units with evidence in them, and `--head` now detects renames instead of reporting a delete and a
  new file.
- Source snapshot export (#84): the runner writes the snapshot from the commit's blobs (`git ls-tree` and
  `git cat-file --batch`) instead of `git archive`, so the target's `.gitattributes` no longer drops files
  (`export-ignore`) or rewrites them (`export-subst`), and filter drivers in the target's `.git/config` do not run.
  The snapshot now has the same bytes as the evidence check reads with `git show`. Symbolic links that point
  outside the snapshot (absolute, or out through other links) are left out and listed in
  `<snapshot>.skipped-links.json` instead of stopping the run with an unhandled error.
- `automerge.py finish` no longer treats "no check run yet" as passed, updates a branch that is behind `main`
  (required by the strict branch protection) before waiting for CI again, and stops on requested changes or
  unresolved review threads, as `docs/development-workflow.md` already stated. The whole flow is now unit-tested.
- `atlas_graph.py build` reads `SOURCE_PATH` / `SOURCE_EXCLUDE` from `gate-config.env` and writes to
  `01-code-graph/graphify` by default, so the graph is built with the same exclusions as `G-GRAPHIFY`; it converts
  Git Bash paths (`/c/...`), keeps `GRAPHIFY_CMD` paths with spaces intact, and also detects changes to a target
  that is not a git repository.
- graphify is pinned to the tested commit (`GRAPHIFY_TESTED_REF`) in CI and in the install instructions, and
  `atlas_graph.py` warns about an unknown `graph.json` schema version.
- `automerge.py finish` reports a head branch that GitHub already deleted on merge ("Automatically delete head
  branches") as deleted instead of asking for a manual deletion, including when the automatic deletion races with it.
- Generated repositories record `framework=codebase-atlas` (and `based_on=reverse-spec-flow 2.2.1`) in
  `FRAMEWORK-VERSION`.

## [0.1.0] - 2026-11-25

First release, based on reverse-spec-flow 2.2.1.

### Added

- **graphify as the code analysis tool** (GP-108).
  - `tools/atlas_graph.py` (Python standard library only): `build` runs graphify (`extract --code-only` and
    `cluster-only`) outside the target, records the source commit in `build-info.json` and writes an `inventory.md`
    (files per directory, cross-directory dependencies, highly connected symbols); `crosscheck`, `edge-gap`,
    `inventory` and `stale` compare the graph with `code-graph.md`.
  - `init.sh --code-graph-tool graphify|none` (default `graphify`, overridable with `ATLAS_CODE_GRAPH_TOOL`), which
    writes `CODE_GRAPH_TOOL` to `gate-config.env` and copies the helper to `spec-extraction/tools/`.
  - Gates `G-GRAPHIFY` (FAIL when a source file found by graphify belongs to no node of `code-graph.md`, or when the
    graph was built at a different commit than `scope.md`) and `G-GRAPHIFY-EDGE` (WARN for module dependencies missing
    from the edge registry), run by `gates.sh phase1` and `gates.sh graphify`.
  - Step 1-1b in the procedure, GP-108 in `pipeline.md`, selftest T7, and `docs/graphify-integration.md`.
  - Paths that point at the whole target (`.`, `*`, `**/*`) do not count as coverage (`BROAD`), so the gate cannot be
    passed with one catch-all node. `G-GRAPHIFY` runs again in `gates.sh phase4` before completion is declared.
  - `build` records the files graphify did not parse, by extension (`not_in_graph_by_ext` in `build-info.json` and a
    section in `inventory.md`), so languages graphify does not support stay visible for the Playbook's enumeration.
- **Auto-Pilot merge**, ported from github-copilot-dashboard: `scripts/automerge.py` (`mode`, `finish`, `branch`),
  `CHG_DEV_AUTO_PILOT=true` in `.env.example`, the `Branch Name Check` workflow, and
  `docs/development-workflow.md`. Pull requests from forks are never auto-merged (and their head branch is never deleted).
- GitHub repository setup: CI (Python unit tests on 3.10/3.12/3.13, ruff, shell syntax, selftest, graphify
  end-to-end), secret scanning (gitleaks), Dependabot for GitHub Actions, issue and pull request templates,
  CODEOWNERS, FUNDING (Buy Me A Coffee), SECURITY, SUPPORT, NOTICE and a Contributor Covenant code of conduct.

[0.1.0]: https://github.com/sun-flat-yamada/codebase-atlas/releases/tag/v0.1.0
