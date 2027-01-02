# Changelog

## Unreleased

### Added

- mypy is now part of CI (#1094): a blocking `static-code-analysis` job checks the core modules (`_canmatrix`, `Signal`, `Frame`, `Ecu`, `ArbitrationId`, `Define`), plus a non-blocking whole-package run as an informational trend. The former `mypy.ini` is replaced by a `[tool.mypy]` section in `pyproject.toml` (python_version 3.9, ignore_missing_imports) with a `canmatrix.formats` override that keeps the known format-converter errors out for now; `mypy` is pinned in the new `dev` extra.

### Fixed

- `canmatrix.copy.copy_frame()` with a frame id that does not exist in the source matrix no longer crashes with `AttributeError` (on `frame.name` of the `None` lookup result): it logs a warning and copies nothing (returns `False`) (#1107 stage-2 cleanup).
- `canmatrix.compare.compare_signal()` no longer crashes with `TypeError` when comparing signals whose `min`/`max` is unset (`None`): unset bounds now compare equal only to each other, unset vs. set is reported as changed, and set bounds still compare numerically across int/float/Decimal spellings (#1107 stage-2 cleanup).
- json/yaml export with native types (`jsonNativeTypes`/`yamlNativeTypes`, the yaml default) and "export all" no longer crashes with `TypeError` on signals whose `min`/`max` is explicitly `None`: the bound keys are omitted from the export (no fallback to calculated values); the legacy non-native export keeps its historical `'None'` string (#1107, decision from #1119).
- dbc import stores `SIG_GROUP_` group ids as `int` now, matching the `Frame.add_signal_group` annotation and all other importers (arxml, fibex, eds, convert); previously they were kept as `str`. The dbc export is unchanged (it writes `str(id)`), but json/yaml exports of dbc-imported matrices now write the group id as a number instead of a string (#1107, decision from #1119).
- dbc export no longer crashes on signals whose `min`/`max` is explicitly `None` (previously `TypeError` in the GenSigStartValue `phys2raw()` check and `IndexError` in the SG_ line's `format_float()`): since dbc mandates numeric `[min|max]` bounds in every SG_ line, an unset bound is exported as `0` with a `logging.warning` naming the affected signals. Such signals still get no GenSigStartValue export, consistent with the #1113 decision for the other formats (#1107, decision from #1119).
- **dbc import treats `[0|0]` as unset limits** (matching common tool behavior; symmetric to the `[0|0]`+warning export of unset bounds): a signal whose SG_ line reads `[0|0]` now gets `min`/`max` = `None` instead of `0`/`0`, so export/import roundtrips preserve the unspecified state. **Attention, users with genuine zero ranges**: a genuinely intended `[0|0]` range is indistinguishable from "unset" in dbc and is now treated as unset as well — if you rely on exact `0`/`0` bounds, check your imports after updating (#1107, decision from #1119).
- `Signal.phys2raw()` no longer raises `TypeError` on signals without `min`/`max` limits (the range checks are skipped when no limits are set; signals with limits are unchanged) — this also fixes the arxml and CCL/C-code export of such signals, which crashed in the same range checks. dbf import now reads empty min/max cells as unset limits (matching the empty-cell export from #1113; previously the dbf roundtrip crashed on them) and json/yaml import reads the `'None'` strings that the legacy non-native export writes for unset bounds back as unset (`None`) limits instead of crashing (#1107, decision from #1119).
- `CanMatrix.decode()` with an unknown frame id no longer crashes with `AttributeError` in matrices without J1939 frames (it logs a warning and returns `{}` instead, consistent with the J1939 branch), and the ID-conflict log path in `CanMatrix.merge()` no longer crashes when the conflicting frame cannot be resolved by `frame_by_id()` (it logs the raw arbitration id instead of a name); both latent `None` bugs were marked as open points in #1104.
- csv/xls/dbf export of a signal whose `min`/`max` is explicitly `None` no longer crashes with `TypeError`: the range/min/max cells are exported empty (no fallback to calculated values), and the dbf start-value export skips such signals via `utils.start_value_is_exported()` (#1107, decision from #1112).
- `CsvRow.to_csv()`/`__str__` (csv export) no longer crash on rows with non-string cells (e.g. int cells from `xls_common.get_signal()`); cells are converted with `str()` (#1107).
- dbf import no longer crashes with `AttributeError` on inconsistent entries (description/attribute blocks referring to unknown frames, ECUs or signals, or malformed description lines); it logs a warning and skips the entry instead (#1107).
- kcd and xlsx export of a signal whose `min`/`max` is explicitly `None` no longer crashes with `TypeError`: the bounds are omitted/empty (no fallback to calculated values), consistent with the csv/xls/dbf decision from #1113; in kcd an explicitly set `max` of 0 is preserved even when `min` is unspecified (#1107).
- fibex export of a frame marked as SecOC message (`SC_Message=yes`) no longer crashes with `TypeError` when the `SCP_AuthInfoTxLength`/`SCP_FreshnessValueTxLength` define or its default is missing: it logs a warning naming the frame and the define and skips the affected attribute/byte-length adjustment instead (#1107).
- fibex multiplex export: the DYNAMIC-PART/STATIC-PART short names now follow the file convention (the element ID) instead of naming an arbitrary signal via a stale loop variable, and frames with an invalid multiplexer configuration are skipped with a `logging.warning` instead of exporting a partial multiplexer (#1107).
- Encoding and decoding of 16 bit float signals (IEEE 754 half precision) no longer crashes with `KeyError: 16`.
- ARXML export writes a `DATA-CONSTR` for a float signal whose limits differ from the ones the loader falls back to, so a round trip no longer turns its min/max (e.g. `-40`/`150`) into the int32 range.
- dbc and dbf export write the index of an ENUM attribute also for signals without a frame, so the result of `canconvert --signals` can be loaded again.

## 1.4.0

### Added

- Recursive encode/decode support for forests of independent and nested multiplexer trees, including static signals, value ranges and deterministic packing of all active branches.
- `MultiplexerCondition` and `Signal.multiplexer_conditions` for lossless multi-parent AND conditions; single-parent legacy access remains available through `muxer_for_signal` and `mux_val_grp`.
- Defined errors for missing selector values, unknown parents, duplicate selectors, cycles, active-branch overlaps and unsupported format exports.
- Lossless DBC import/export for multiple root multiplexers, nested `SG_MUL_VAL_` relationships and multiple value ranges.
- Multiplexer-condition roundtrips in compact and `ExportAll` JSON/YAML representations.
- ARXML multiplex export for supported selector trees, with explicit errors for structures that cannot be represented losslessly.
- Acceptance tests with independently created local data for independent roots, nested selectors and multiple ranges, plus deep-nesting, sibling-selector, multi-parent and validation tests.

### Changed

- `Frame.is_complex_multiplexed` is retained for compatibility but no longer selects the codec implementation or causes complex frames to be skipped.
- Formats that cannot preserve advanced multiplexing raise `UnsupportedMultiplexError` instead of silently dropping frames or relationships.
- Signal renaming updates every multiplexer parent reference.
- `CanMatrix.remove_frame()` now accepts a frame instance or a frame name and is the canonical frame-removal API; internal call sites were switched over.
- `Signal` attrs converters for `factor`, `initial_value`, `min` and `max` are now named module-level functions instead of lambdas, so mypy can process them (#315). Behavior is unchanged.

### Fixed

- ARXML export writes a `DATA-CONSTR` for a signal whose limits narrow its raw range, so a round trip no longer widens that range back to the full bit range.
- Docstring of `CanMatrix.remove_signal()` incorrectly referred to frames (copy-paste error).
- DBC and DBF import no longer apply the `GenSigCycleTime` define default (`BA_DEF_DEF_`) to signals without an own value: it gave signals a cycle time the file never specified and could change `effective_cycle_time` (gcd over all cycle times) of otherwise correct frames. The `GenMsgCycleTime` frame default from #1082 is kept. See #1082, #1087.
- `j1939_decoder`: BAM reassembly state is now kept per (source address, PGN), so concurrent BAM transfers from different sources no longer mix; mismatched transfers are logged instead of corrupting data. The bundled `j1939.dbc` is loaded lazily on the first `decode()` call via `importlib.resources`, so importing the module performs no file access.

### Compatibility notes

- `CanMatrix.del_frame()` is deprecated (emits `DeprecationWarning`) and delegates to `remove_frame()`; it will be removed in the next major release.
- Existing simple-multiplex encode/decode behavior and named selector values remain supported.
- `EncodingComplexMultiplexed` remains importable for compatibility, but complex frames no longer raise it merely because they are complex multiplexed.
- `muxer_for_signal` is meaningful as a legacy view only for single-parent signals; multi-parent signals use `multiplexer_conditions`.
- ARXML rejects multi-parent AND conditions, overlapping byte regions for independent roots/static signals, signal groups and PDU containers. Selector width, raw-range and expansion limits are documented in `docs/formats.rst`.
