# Examples

Collection of small scripts built on top of canmatrix. Most of them are
standalone proof-of-concept scripts; the CCL generator below is maintained
and covered by tests.

## CCL generator (`createccl.py`)

Generates a small C communication layer (CCL) for **one dedicated ECU** out
of a CAN matrix: `ccl.h` / `ccl.c` with receive dispatch, signal
encode/decode, a cyclic transmit scheduler and optional change callbacks.
The generated code targets MCUs: no `malloc`, no floating point requirement
(optional), C11.

This is the successor of the 2016 proof of concept, which only copied raw
frames into mailboxes. The generated code is now produced from Jinja2
templates (`templates/ccl/`) instead of string concatenation.

### Requirements

```bash
pip install -e .            # canmatrix itself (from the repository root)
pip install -e .[ccl]       # plus jinja2, needed to render the templates
```

### Usage

```bash
python3 examples/createccl.py <matrix-file> <ECU-Name> [options]
```

| Option | Meaning |
|---|---|
| `-o DIR`, `--output-dir DIR` | output directory for `ccl.h`/`ccl.c` (default: current directory) |
| `--no-floating-point` | integer scaling: struct fields become `int64_t` holding `physical * CCL_SCALE_<Frame>_<Signal>` instead of `double` |
| `--on-change` | generate `CCL_ON_CHANGE_<Frame>_<Signal>` callbacks for received signals (the application must implement them) |

Exit codes: `0` success, `1` input/validation error (all problems are listed
on stderr), `2` command line usage error.

Example:

```bash
python3 examples/createccl.py tests/files/dbc/test_frame_decoding.dbc CCL_TEST -o out
```

### Generated API

* `void processFrame(uint32_t can_id, const uint8_t *data, uint8_t dlc)` —
  receive dispatch. Looks up `can_id` and decodes the payload directly into
  the matching `ccl_rx_<Frame>` struct. Unknown IDs and frames with a
  smaller `dlc` than the frame DLC are ignored. Bit 31 of `can_id`
  (`CCL_EFF_FLAG`) marks extended (29 bit) IDs, following the SocketCAN
  convention.
* `CclRx_<Frame>_t ccl_rx_<Frame>` / `CclTx_<Frame>_t ccl_tx_<Frame>` —
  per-frame signal structs (physical values, `double` or scaled `int64_t`).
* `void ccl_encode_<Frame>(const CclTx_<Frame>_t *src, uint8_t *dst, uint8_t *dlc)` —
  pack a frame; `dst` is fully overwritten.
* `void ccl_send_<Frame>(void)` — encode the global `ccl_tx_<Frame>` and hand
  it to `ccl_transmit`.
* `void ccl_cyclic_tx(uint32_t now_ms)` — cyclic scheduler. Call
  periodically with the current time in ms; every Tx frame with a cycle time
  is sent when its period has elapsed (first call sends all, wrap-around
  safe, no burst after long pauses).
* `extern void ccl_transmit(uint32_t can_id, const uint8_t *data, uint8_t dlc)` —
  transmit hook that **the application must implement** (CAN driver glue).
* `extern void CCL_ON_CHANGE_<Frame>_<Signal>(...)` — only with
  `--on-change`; called from `processFrame` when a received signal value
  changes (suppressed on the first decode of each signal).

Frame and signal comments from the matrix are emitted as Doxygen comments.
Multiplexed frames decode/encode only the currently active mux group; the
multiplexer signal value selects the group.

### Limits

* Classic multiplexing only (one multiplexer per frame, single-value or
  range conditions). Extended/nested multiplexing, PDU containers and ASCII
  signals are rejected with a clear error.
* IEEE 754 float signals (32/64 bit) are supported in the default
  floating point mode only.
* `--no-floating-point` requires factor/offset with at most 9 decimal places
  and a scaling result that fits into `int64_t`.
* Unused (fill) bits are encoded as 0. Overlapping signals are tolerated
  like in canmatrix core (little endian wins during encode) and reported as
  a warning during generation.
* Receive dispatch is a linear table search (O(number of Rx frames)).
* `ccl_send_<Frame>` uses a stack buffer of the frame size.
* Encode rounding is half away from zero (Python's `round` uses banker's
  rounding); physical values must be within the signal's raw range.
* J1939 fill-bit handling is not special-cased (fill bits are 0).

### Tests

`tests/test_ccl_generator.py` covers bit-layout parity with canmatrix core,
validation, the CLI, golden snapshots (`tests/reference/ccl/`) and — when a
real gcc is available — strict compilation
(`gcc -Wall -Werror -Wpedantic -std=c11`) plus runtime self tests
(encode/decode roundtrip against core, multiplexing, CAN FD, scheduler time
warp, callbacks, integer mode). The CI job `ccl-generator` runs them on
ubuntu-latest; the main test job runs the Python-side tests everywhere.

## Further examples

All scripts below assume canmatrix is installed (`pip install -e .` from the
repository root) and are run from the repository root unless noted otherwise.

| Script | What it does | Invocation |
|---|---|---|
| `decodeFrame.py` | Decode one frame payload against a matrix; prints raw and physical value per signal. | `python3 examples/decodeFrame.py tests/files/dbc/test_frame_decoding.dbc 1#8d00100100820100` |
| `encodeFrame.py` | Interactively encode frames: prompts for each signal value and prints the result as `<ID>#<hexdata>`. | `python3 examples/encodeFrame.py tests/files/dbc/test.dbc` |
| `exampleJoin.py` | Join two J1939 matrices (PGN-based, extended IDs only) by merging signals with equal start bits; writes `target.dbc` and `target.xlsx`. | `python3 examples/exampleJoin.py` |
| `exampleMerge.py` | Copy single frames and a whole ECU (with its frames) from two matrices into a new target matrix; writes `target.dbc`. | `python3 examples/exampleMerge.py` |
| `createCMacros.py` | Generate C store/decode macros for the signals of a matrix. | `python3 examples/createCMacros.py tests/files/dbc/test.dbc out.c` |
| `createJ1939Dbc.py` | Build a small demo J1939 matrix in code and export it as `example_j1939.dbc`. | `python3 examples/createJ1939Dbc.py` |
| `fr_dump.py` | Dump FlexRay frames (slot, cycles, PDUs, signal groups) from an ARXML file. | `python3 examples/fr_dump.py <flexray.arxml>` |
| `dissect_cannelloni.lua` | Wireshark dissector (Lua plugin, not Python) for CAN frames tunneled with [cannelloni](https://github.com/mguentner/cannelloni). | install into Wireshark's plugin directory |

`fr_dump.py` requires a FlexRay ARXML as input; no FlexRay sample file
ships in `tests/files/`, so the script could not be verified against a
repository file.

`cmTemplate.xlsx` is a fill-in starting point for XLSX imports: its first
sheet carries the column structure the importer expects (row 1 heads:
`Byteorder`/`Signal Not Available` … `Value`, ECU names in between) plus
example rows matching `tests/files/dbc/test.dbc`. Copy it, replace the
example rows with your own frames/signals/ECUs and load it with
`canmatrix.formats.loadp_flat("cmTemplate.xlsx")`. The importer reads the
first sheet only — sheet names do not matter.
