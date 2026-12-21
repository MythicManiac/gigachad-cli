# Working on Gigachad CLI

Rules for anyone (human or agent) changing this repository.

## Documentation hierarchy

1. **[README.md](README.md) — master spec.** Describes what the end user gets,
   in non-technical terms. Owned by the project owner; it is the only
   document that defines desired behaviour. Everything else is downstream of
   it.
2. **[DESIGN.md](DESIGN.md) — technical spec.** Project structure, omp
   invocation, protocol, terminal handling, testing strategy. Derived from
   the README; may change frequently; may propose structural changes, but
   must never contradict the README. When implementation details are
   discovered to differ from DESIGN.md, update DESIGN.md in the same change.
3. **AGENTS.md — this file.** Process and conventions.
4. Code and tests implement DESIGN.md.

Flow of change: a behaviour change starts in README.md, propagates to
DESIGN.md, then to code and tests. A purely technical change starts in
DESIGN.md. Never change behaviour in code without the README reflecting it.

## Process

- Plan before implementing. For a new feature or a behaviour change, write
  or update the spec documents first, commit them, and get the owner's
  confirmation before writing code.
- Ask the owner only about genuine tradeoffs (dependencies, UX choices,
  scope). Decide the rest and state the decision.
- Commit as you go: one commit per coherent step (docs, scaffold, feature,
  tests). Keep commits small enough to read.
- Verify before declaring done: run the test suite and a smoke run of the
  changed path (against the fake omp; the real omp is exercised only by the
  owner).
- Releasing is automatic: every push to `master` whose tests pass is
  released as `v<MAJOR>.<N>` with the script attached. Never tag by hand.
  Bump `MAJOR` in `gigachad.py` only for a backwards-incompatible change;
  a new major is a statement that users may need to adapt.

## Technical constraints

- `gigachad.py` is a single file using only the Python standard library,
  targeting Python 3.12+. No compatibility shims for older versions.
- Adding a third-party runtime dependency (and thereby turning the script
  into a package) is a tradeoff that must be raised with the owner, never
  decided unilaterally. The bar: the stdlib solution is unmaintainable, not
  merely inconvenient.
- Dev dependencies are managed with the system-wide `poetry`
  (`pyproject.toml`; install with `poetry install --no-root`). Tests use
  `pytest`.
- Tests never invoke the real `omp`. They emulate omp's documented
  behaviour (`tests/fake_omp.py`) based on omp's CLI reference and the JSON
  event stream shape recorded in DESIGN.md. Live testing against the real
  binary is manual and done by the owner.
- The model must never receive any capability beyond the text protocol in
  DESIGN.md. Any change to the omp invocation must preserve `--no-tools` and
  the `tools.declared` empty-check.

## Naming

Project name: **Gigachad CLI** (`gigachad`, `gigachad-cli`). The working
directory name (`llm-cli`) is incidental and not used anywhere in the
project.
