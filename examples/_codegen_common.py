"""Shared helpers for the C code generators in this directory.

Used by both ``createccl.py`` (CCL generator) and ``createCMacros.py``
(macro generator): bit-layout computation replicating canmatrix core
packing, C identifier sanitizing, scaling constants, input validation and
problem collection. Keep this module free of generator-specific logic;
generator-specific view models stay in the individual scripts.

Import note: the generators add their own directory to ``sys.path`` before
importing this module, so it works both when run as a script and when
loaded as a module (e.g. by the tests).
"""

import re
from dataclasses import dataclass
from decimal import Decimal

#: maximum number of decimal places of factor/offset supported in integer mode
MAX_INT_DECIMALS = 9

C_KEYWORDS = frozenset(
    "auto break case char const continue default do double else enum extern "
    "float for goto if inline int long register restrict return short signed "
    "sizeof static struct switch typedef union unsigned void volatile while "
    "bool true false "
    "uint8_t uint16_t uint32_t uint64_t int8_t int16_t int32_t int64_t".split()
)


class CodegenError(Exception):
    """Collection of validation/generation problems."""

    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__("\n".join(self.problems))


@dataclass
class BitRun:
    """Continuous bits of one signal inside one frame byte.

    Physical bits phys_lo .. phys_lo+width-1 of frame byte ``byte`` hold the
    signal value bits value_lo .. value_lo+width-1 (same direction, verified
    against canmatrix core packing).
    """

    byte: int
    phys_lo: int
    value_lo: int
    width: int

    @property
    def mask(self):
        return (1 << self.width) - 1

    @property
    def phys_mask(self):
        return self.mask << self.phys_lo

    @property
    def keep_mask(self):
        return (~self.phys_mask) & 0xFF


def compute_runs(frame, signal):
    """Map signal value bits to physical frame bits.

    Replicates the bit layout of canmatrix core (Frame.signals_to_bytes /
    Frame.bitstring_to_signal_list) exactly; verified against core encode and
    decode for all signals of the test matrices. Returns (runs, entries) with
    runs as list of BitRun and entries as (value_bit, byte, bit_in_byte).
    """
    size_bytes = frame.size
    entries = []  # (value_bit, byte, bit_in_byte)
    if signal.is_little_endian:
        least = size_bytes * 8 - signal.start_bit
        most = least - signal.size
        for j in range(signal.size):
            index = most + j
            chunk, bit_in_chunk = divmod(index, 8)
            entries.append((signal.size - 1 - j,
                            (size_bytes - 1) - chunk,
                            7 - bit_in_chunk))
    else:
        for j in range(signal.size):
            index = signal.start_bit + j
            byte, bit_in_byte = divmod(index, 8)
            entries.append((signal.size - 1 - j, byte, 7 - bit_in_byte))

    runs = []
    by_byte = {}
    for value_bit, byte, bit in entries:
        by_byte.setdefault(byte, []).append((bit, value_bit))
    for byte, items in by_byte.items():
        items.sort()
        start = 0
        for index in range(1, len(items) + 1):
            if (index == len(items)
                    or items[index][0] != items[index - 1][0] + 1
                    or items[index][1] != items[index - 1][1] + 1):
                chunk = items[start:index]
                runs.append(BitRun(
                    byte=byte,
                    phys_lo=min(b for b, _ in chunk),
                    value_lo=min(v for _, v in chunk),
                    width=len(chunk)))
                start = index
    runs.sort(key=lambda run: (run.byte, run.phys_lo))
    return runs, entries


def sanitize_identifier(name, used, problems, what):
    """Turn an arbitrary matrix name into a unique C identifier.

    ``used`` is the set of already assigned identifiers; collisions are
    appended to ``problems``.
    """
    ident = re.sub(r"[^0-9A-Za-z_]", "_", name)
    if not ident:
        ident = "_"
    if ident[0].isdigit():
        ident = "_" + ident
    if ident in C_KEYWORDS:
        ident = "_" + ident
    if ident in used:
        problems.append(
            "%s name %r collides with another name after C identifier "
            "sanitization (%r)" % (what, name, ident))
    used.add(ident)
    return ident


def doxy_lines(text):
    """Normalize a comment to doxygen-safe lines."""
    if not text:
        return []
    lines = []
    for line in str(text).splitlines():
        line = line.replace("*/", "* /").rstrip()
        lines.append(line)
    return lines


def c_double(value):
    """C double literal with round-trip precision."""
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")):
        raise ValueError("non-finite value %r" % (value,))
    text = repr(number)
    if "." not in text and "e" not in text and "E" not in text:
        text += ".0"
    return text


def to_decimal(value):
    """Decimal representation with the intended decimal value.

    canmatrix stores factors/offsets as Decimal; a Decimal constructed from
    a binary float carries its full binary expansion (Decimal(0.1) is
    0.1000000000000000055511151231257827...). Going through the shortest
    float roundtrip recovers the intended decimal value (0.1). Ints stay
    exact.
    """
    if isinstance(value, int):
        return Decimal(value)
    return Decimal(repr(float(value)))


def decimals(value):
    """Number of decimal places of a factor/offset value (trailing zeros
    removed, so 1.0 needs 0 and 0.50 needs 1)."""
    dec = to_decimal(value)
    if not dec.is_finite():
        raise ValueError("non-finite value %r" % (value,))
    dec = dec.normalize()
    exponent = dec.as_tuple().exponent
    return max(0, -exponent) if isinstance(exponent, int) else 0


@dataclass
class Scaling:
    """Scaling constants for one signal, in both generator modes."""

    use_float: bool
    # float mode: C double literals
    factor_c: str = "1.0"
    offset_c: str = "0.0"
    # integer mode: field value = physical value * scale,
    # raw = round((field - offset_int) / factor_int)
    factor_int: int = 1
    offset_int: int = 0
    scale: int = 1


def compute_scaling(signal, use_float, problems, prefix):
    """Validate and compute the scaling constants of one signal.

    Appends problems for unsupported precision, zero factor or int64
    overflow (integer mode). Returns a Scaling with defaults for anything
    that could not be computed.
    """
    scaling = Scaling(use_float=use_float)
    try:
        if use_float or signal.is_float:
            scaling.factor_c = c_double(signal.factor)
            scaling.offset_c = c_double(signal.offset)
        if not use_float and not signal.is_float:
            places = max(decimals(signal.factor), decimals(signal.offset))
            if places > MAX_INT_DECIMALS:
                problems.append(
                    "%s: factor/offset need %d decimal places, integer mode "
                    "supports at most %d (--no-floating-point)"
                    % (prefix, places, MAX_INT_DECIMALS))
            scale = 10 ** min(places, MAX_INT_DECIMALS)
            scaling.scale = scale
            scaling.factor_int = int(to_decimal(signal.factor) * scale)
            scaling.offset_int = int(to_decimal(signal.offset) * scale)
            if scaling.factor_int == 0:
                problems.append(
                    "%s: factor rounds to 0 in integer mode" % prefix)
            raw_min, raw_max = signal.calculate_raw_range()
            ends = (int(raw_min) * scaling.factor_int + scaling.offset_int,
                    int(raw_max) * scaling.factor_int + scaling.offset_int)
            if min(ends) < -(2 ** 63) or max(ends) > 2 ** 63 - 1:
                problems.append(
                    "%s: integer mode scaling overflows int64 "
                    "(raw range %s..%s, factor %d, offset %d)"
                    % (prefix, raw_min, raw_max,
                       scaling.factor_int, scaling.offset_int))
    except ValueError as error:
        problems.append("%s: %s" % (prefix, error))
    return scaling


def validate_signal(signal, use_float, problems, prefix):
    """Signal kind and size validation; appends problems (verbatim texts
    shared by both generators)."""
    if signal.is_ascii:
        problems.append("%s: ASCII signals are not supported" % prefix)
    if signal.is_float:
        if signal.size not in (32, 64):
            problems.append(
                "%s: float (IEEE 754) signal with unsupported size %d "
                "(allowed: 32/64 bit)" % (prefix, signal.size))
        if not use_float:
            problems.append(
                "%s: float (IEEE 754) signals are not supported in "
                "--no-floating-point mode" % prefix)
    elif signal.size <= 0 or signal.size > 64:
        problems.append("%s: unsupported signal size %d (allowed: 1..64 bit)"
                        % (prefix, signal.size))


def validate_frame(frame, problems, warnings):
    """Frame size / FD / PDU validation; appends problems and warnings
    (verbatim texts shared by both generators). The empty-frame case is
    handled by the individual generators (different consequences)."""
    if frame.is_pdu_container:
        problems.append("frame %r: PDU containers are not supported" % frame.name)
    if frame.size <= 0:
        problems.append("frame %r: invalid frame size %d" % (frame.name, frame.size))
    if not frame.is_fd and frame.size > 8:
        problems.append(
            "frame %r: classic CAN frame with size %d > 8 byte "
            "(set is_fd for CAN FD)" % (frame.name, frame.size))
    if frame.is_fd and frame.size > 64:
        problems.append(
            "frame %r: CAN FD frame with size %d > 64 byte" % (frame.name, frame.size))
    if frame.is_fd and frame.size not in (list(range(0, 9)) + [12, 16, 20, 24, 32, 48, 64]):
        warnings.append(
            "frame %r: CAN FD size %d is not a valid DLC length "
            "(use frame.fit_dlc())" % (frame.name, frame.size))


def jinja_env(template_dir, description):
    """Build the Jinja2 environment shared by the generators.

    Raises CodegenError with an install hint if jinja2 is missing.
    ``description`` is used in the error message (e.g. "the CCL templates").
    """
    try:
        from jinja2 import Environment, FileSystemLoader, StrictUndefined
    except ImportError:
        raise CodegenError(
            ["jinja2 is required to render %s "
             "(pip install jinja2 or pip install -e .[ccl])" % description])
    return Environment(
        loader=FileSystemLoader(str(template_dir)),
        undefined=StrictUndefined,
        keep_trailing_newline=True,
        trim_blocks=True,
        lstrip_blocks=True,
    )
