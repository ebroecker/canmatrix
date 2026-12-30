# Examples

Collection of small scripts built on top of canmatrix. Most of them are
standalone proof-of-concept scripts; the two C code generators below
(CCL and macros) are maintained and covered by tests.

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

## Macro generator (`createCMacros.py`)

Generates a single C header of **stateless signal access macros** out of a
CAN matrix — the compile-time building block for applications that want no
global state, no structs and no scheduler (that is CCL territory):

* `CM_GET_<Frame>_<Signal>(data)` — decode a physical value from a payload
  buffer (`data` is a `uint8_t` array or pointer)
* `CM_STORE_<Frame>_<Signal>(data, value)` — encode a physical value into a
  payload buffer. STORE respects the surrounding bits (keep masks), so the
  buffer does **not** need to be cleared first.

Both generators share the bit-layout/scaling/validation helpers in
`_codegen_common.py`; the macro header is rendered from
`templates/cmacros/cmacros.h.j2`. The `CM_` prefix keeps the generated
names clear of the CCL `CCL_` prefix, so both headers can be used together.

### Usage

```bash
python3 examples/createCMacros.py <matrix-file> <out.h> [options]
```

| Option | Meaning |
|---|---|
| `-o FILE`, `--output FILE` | target header file (alternative to the positional argument) |
| `--frame LIST` | comma-separated frame names (or CAN IDs) to generate macros for (default: all frames) |
| `--ecu LIST` | comma-separated ECU names; frames the ECUs transmit or receive are selected |
| `--no-floating-point` | integer scaling: macro values become `int64_t` holding `physical * CM_SCALE_<Frame>_<Signal>` |

Exit codes: `0` success, `1` input/validation error (all problems are
listed on stderr), `2` command line usage error.

Example:

```bash
python3 examples/createCMacros.py tests/files/dbc/test.dbc macros.h
python3 examples/createCMacros.py matrix.dbc macros.h --frame EngineData,Status --ecu Engine
```

### Generated macros

```c
uint8_t buf[8];
double v = CM_GET_Status_IntelS16(buf);   /* decode (float mode) */
CM_STORE_Status_IntelS16(buf, 25.5);      /* encode, keeps neighbor bits */
```

* Float mode (default): values are `double`, factor/offset applied in
  `(double)` arithmetic; IEEE 754 float signals (32/64 bit) are supported.
* Integer mode (`--no-floating-point`): values are `int64_t` holding
  `physical * CM_SCALE_<Frame>_<Signal>`; encoding rounds half away from
  zero via the generated `CM_DIV_ROUND` helper.
* **Warning:** the macros evaluate their arguments multiple times (`data`
  once per bit run, in STORE twice per run for read + write). Never pass
  expressions with side effects (`buf[i++]`, `*p++`, `f()`).
* Macros for IEEE 754 float signals use C99 compound literals and are not
  compatible with C++ compilers.

### Limits (when to use CCL instead)

* **Multiplexed frames are rejected** — macros are stateless, mux
  conditions cannot be checked. Use the CCL generator (`createccl.py`),
  which dispatches on the multiplexer value.
* Float signals in `--no-floating-point` mode, PDU containers and ASCII
  signals are rejected (as in CCL).
* No receive dispatch, no transmit scheduler, no change callbacks, no
  per-ECU structs — use CCL for any of that.
* Same signal/frame validation as CCL: 1..64 bit signals, classic CAN up
  to 8 byte, CAN FD up to 64 byte.

### Tests

`tests/test_cmacros_generator.py` mirrors the CCL tests: bit-layout parity
with canmatrix core over all test matrices, validation and CLI tests, and
— with a real gcc — strict compilation plus runtime self tests (STORE byte
parity against core in float and integer mode, GET/STORE roundtrips, keep
masks with pre-filled buffers, float signals, a real DBC). Runs in the same
CI job `ccl-generator` as the CCL tests.
