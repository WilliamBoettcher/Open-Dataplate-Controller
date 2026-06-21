# Reverse-Engineering Status

This project has two useful but not yet fully reconciled evidence streams.

## ROM-Visible Protocol

The recovered HC11 ROM and pin-level emulator expose a compact SCI parser:

- immediate bytes: `C`, `e`, `F`, `G`, `i`, `j`, `k`, `l`, `m`, `n`, `o`, `p`
- raw little-endian setters: `A`, `B`, `D`, `E` followed by two payload bytes
- decimal setters: `a`, `b`, `c`, `d`, `f`, `g`, `h` followed by ASCII digits and `CR`

The Python API, REPL, and GUI currently target this command set.

## Live Hardware Caveat

Live probing of a related unit also produced replies to older line-oriented probes such as `X2<CR>`, `*X02<CR>`, `s<CR>`, `H0<CR>`, and `82<CR>`, while many ROM-visible commands were silent in that campaign.

That means at least one of these is true:

- the tested unit uses a firmware or board variant not represented by the recovered ROM image
- the recovered static analysis still misses a wire-facing parser path
- the external serial path transforms commands before they reach the ROM-visible parser
- some device state or board input condition gates which parser responds

## Practical Guidance

Before sending write commands to hardware:

1. Confirm the electrical interface and inversion.
2. Start with read-only probes and the REPL `verify` command.
3. Compare observed replies against `docs/PROTOCOL.md`.
4. Treat a silent `F` command or a valid line-oriented reply as evidence that the unit may need a different protocol adapter.

## Useful Anchors

- SCI parser: `F0F9`
- snapshot builder: `F3D9`
- measured-stir formatter: `F410`
- internal formatter path for measured stir: `FCF1`
- tach edge detection on `PD2`: `F7AC`
- tach delta to measured stir field: `F9A2`
- Port-B scan helpers: `FE16`, `FE1B`

See `docs/disassembly/ANNOTATION_SUMMARY.md` and `docs/disassembly/plate_rom_annotated.DIS` for the current annotated listing.
