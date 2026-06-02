# Migen Reference Repository

A read-only copy of the [m-labs/migen](https://github.com/m-labs/migen) source code is available at `vendor/migen/` in this repository. It is cloned automatically on session start.

## When to use it

Consult `vendor/migen/` whenever you need to understand:

- How Migen modules, signals, and records are defined (`migen/fhdl/`)
- How the Migen `If`, `Case`, `FSM`, and other control-flow constructs work (`migen/fhdl/structure.py`)
- How simulation works (`migen/sim/`)
- How the Migen build system and platform targets function (`migen/build/`)

This is especially useful when reading the linien gateware code under `gateware/`, which is written using Migen.

## Important: read-only

**Do not edit any files inside `vendor/migen/`.** This directory is a reference clone and is not part of the linien project. It is excluded from version control and exists only so you can look up Migen internals without leaving the repo.
