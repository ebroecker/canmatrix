# -*- coding: utf-8 -*-
# Copyright (c) 2013, Eduard Broecker
# All rights reserved.
#
# Redistribution and use in source and binary forms, with or without modification, are permitted provided that
# the following conditions are met:
#
#    Redistributions of source code must retain the above copyright notice, this list of conditions and the
#    following disclaimer.
#    Redistributions in binary form must reproduce the above copyright notice, this list of conditions and the
#    following disclaimer in the documentation and/or other materials provided with the distribution.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR IMPLIED
# WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A
# PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE FOR ANY
# DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO,
# PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
# CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR
# OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH
# DAMAGE.

import decimal
import re
import logging
import typing
from builtins import *

import canmatrix
from canmatrix.Frame import Frame
from canmatrix.Signal import Signal
from canmatrix._canmatrix import matrix_class

logger = logging.getLogger(__name__)


def get_frame_info(db, frame):
    # type: (canmatrix.CanMatrix, canmatrix.Frame) -> typing.List[str]
    ret_array = []  # type: typing.List[str]

    if db.type == matrix_class.CAN:
        # frame-id
        if frame.arbitration_id.extended:
            ret_array.append("%3Xxh" % frame.arbitration_id.id)
        else:
            ret_array.append("%3Xh" % frame.arbitration_id.id)
    elif db.type == matrix_class.FLEXRAY:
        ret_array.append("TODO")
    elif db.type == matrix_class.SOMEIP:
        ret_array.append("%3Xh" % frame.header_id)

    # frame-Name
    ret_array.append(frame.name)

    ret_array.append(frame.effective_cycle_time)

    # determine send-type
    if "GenMsgSendType" in db.frame_defines:
        ret_array.append(frame.attribute("GenMsgSendType", db=db))
        if "GenMsgDelayTime" in db.frame_defines:
            ret_array.append(frame.attribute("GenMsgDelayTime", db=db))
        else:
            ret_array.append("")
    else:
        ret_array.append("")
        ret_array.append("")
    return ret_array


def get_byte_base(options, option_name):
    # type: (typing.Dict[str, typing.Any], str) -> int
    byte_base = options.get(option_name, 1)
    if isinstance(byte_base, bool) or not isinstance(byte_base, int) or byte_base not in (0, 1):
        raise ValueError("{} must be the integer 0 or 1".format(option_name))
    return byte_base


def _format_number(number):
    # type: (typing.Any) -> str
    # Keep the compact spelling of "%g" whenever it represents the value exactly.
    factory = decimal.Decimal if isinstance(number, (int, decimal.Decimal)) else float
    number = factory(number)
    compact = "%g" % number
    if factory(compact) == number:
        return compact
    return str(number)


def get_range(sig):
    # type: (canmatrix.Signal) -> str
    return _format_number(sig.min) + ".." + _format_number(sig.max)


def get_range_or_empty(sig):
    # type: (canmatrix.Signal) -> str
    """Physical range "min..max", or "" when min or max is not specified (None).

    Decision #1107: a missing min/max means "not specified" and is exported as
    an empty cell; deliberately no calc_min()/calc_max() fallback here. The
    attrs defaults already compute values at construction time when wanted, and
    a computed value in the export would suggest the user had defined it."""
    if sig.min is None or sig.max is None:
        return ""
    return get_range(sig)


def min_max_or_empty(sig):
    # type: (canmatrix.Signal) -> typing.Tuple[typing.Any, typing.Any]
    """(min, max) with unspecified (None) values replaced by "" (decision #1107).

    For formats that export min and max as separate cells (dbf), where each
    cell is empty independently. Callers must not pass the "" cells to numeric
    operations; check for "" first."""
    return ("" if sig.min is None else sig.min, "" if sig.max is None else sig.max)


def set_range(signal, mini, maxi, additional_columns):
    # type: (canmatrix.Signal, typing.Any, typing.Any, typing.Iterable[str]) -> None
    """Set min and max, and the offset or sign if they follow from the range.

    Attributes with an additional column, such as signal.offset, are not changed."""
    if "signal.min" not in additional_columns:
        signal.min = mini
    if "signal.max" not in additional_columns:
        signal.max = maxi
    if "signal.offset" in additional_columns or "signal.is_signed" in additional_columns:
        return
    if not 0 < signal.size <= 128:  # Signal.calculate_raw_range() has a limit of 128 bits, too
        return

    # the ranges for offset 0 that use all bits of the signal
    half = 2 ** (signal.size - 1)
    signed_range = sorted((signal.factor * -half, signal.factor * (half - 1)))
    unsigned_range = sorted((signal.factor * 0, signal.factor * (2 * half - 1)))
    if [mini, maxi] == signed_range:
        signal.is_signed = True
    elif maxi - mini == unsigned_range[1] - unsigned_range[0] or mini < unsigned_range[0]:
        # the full range moved by the offset, or a minimum that needs an offset
        signal.offset = mini - unsigned_range[0]


def set_full_range(signal, additional_columns):
    # type: (canmatrix.Signal, typing.Iterable[str]) -> None
    """Set min and max of a signal without a range in the sheet, after its size, sign, factor and offset are known.

    Attributes with an additional column, such as signal.min, are not changed."""
    if "signal.min" not in additional_columns:
        signal.min = signal.calc_min()
    if "signal.max" not in additional_columns:
        signal.max = signal.calc_max()


def add_missing_columns(db, frame_columns, signal_columns, values_in_rows):
    # type: (canmatrix.CanMatrix, typing.List[str], typing.List[str], bool) -> None
    """Add the columns that load() needs to get the same signals and frames again.

    Without them, load() takes the offset and the sign from the range and a frame has 8 bytes or more.
    If values_in_rows is True, signals with a value table are written without their range, load() uses the full one."""
    def is_range_known(signal):
        # type: (canmatrix.Signal) -> bool
        if not (values_in_rows and signal.values) or signal.min is None or signal.max is None:
            return True
        return (signal.min, signal.max) == (signal.calc_min(), signal.calc_max())

    def is_scaling_known(signal):
        # type: (canmatrix.Signal) -> bool
        loaded = Signal(size=signal.size, factor=signal.factor, offset=0, is_signed=False)
        signal_range = get_range_or_empty(signal)
        if signal_range and not (values_in_rows and signal.values):
            mini, maxi = (loaded.float_factory(limit) for limit in signal_range.split(".."))
            if (mini, maxi) != (0, 1):  # dump() leaves this range empty
                set_range(loaded, mini, maxi, ["signal." + column for column in signal_columns])
        return all(column in signal_columns or getattr(loaded, column) == getattr(signal, column)
                   for column in ("is_signed", "offset"))

    def is_size_known(frame):
        # type: (canmatrix.Frame) -> bool
        loaded = Frame(size=8, signals=frame.signals)
        loaded.calc_dlc()
        return loaded.size == frame.size

    signals = [signal for frame in db.frames for signal in frame.signals]
    if not all(is_scaling_known(signal) for signal in signals):
        signal_columns += [column for column in ("is_signed", "offset") if column not in signal_columns]
    if not all(is_range_known(signal) for signal in signals):
        signal_columns += [column for column in ("min", "max") if column not in signal_columns]
    if "is_float" not in signal_columns and any(signal.is_float for signal in signals):
        signal_columns.append("is_float")
    if "size" not in frame_columns and not all(is_size_known(frame) for frame in db.frames):
        frame_columns.append("size")
    # load() takes frames with more than 8 bytes for CAN FD
    if "is_fd" not in frame_columns and any(frame.is_fd and frame.size <= 8 for frame in db.frames):
        frame_columns.append("is_fd")


def get_signal(db, frame, sig, motorola_bit_format, byte_base=1):
    # type: (canmatrix.CanMatrix, canmatrix.Frame, canmatrix.Signal, str, int) -> typing.Tuple[typing.List, typing.List]
    front_array = []  # type: typing.List[typing.Union[str, float]]
    back_array = []
    if motorola_bit_format == "msb":
        start_bit = sig.get_startbit(bit_numbering=1)
    elif motorola_bit_format == "msbreverse":
        start_bit = sig.get_startbit()
    else:  # motorolaBitFormat == "lsb"
        start_bit = sig.get_startbit(bit_numbering=1, start_little=True)

    # start byte
    front_array.append(int(start_bit / 8) + byte_base)
    # start bit
    front_array.append(start_bit % 8)
    # signal name
    front_array.append(sig.name)

    # eval comment:
    comment = sig.comment if sig.comment else ""

    # eval multiplex-info
    if frame.is_complex_multiplexed:
        for signal in frame.signals:
            if signal.muxer_for_signal is not None:
                comment = "Mode {} = {}".format(sig.muxer_for_signal, sig.multiplex)
    else:
        if sig.multiplex == 'Multiplexor':
            comment = "Mode Signal: " + comment
        elif sig.multiplex is not None:
            comment = "Mode " + str(sig.multiplex) + ":" + comment

    # write comment and size of signal in sheet
    front_array.append(comment)
    front_array.append(sig.size)

    # start-value of signal available
    front_array.append(sig.initial_value)

    # SNA-value of signal available
    if "GenSigSNA" in db.signal_defines:
        sna = sig.attribute("GenSigSNA", db=db)
        if sna is not None:
            sna = sna[1:-1]
        front_array.append(sna)
    # no SNA-value of signal available / just for correct style:
    else:
        front_array.append(" ")

    # eval byteorder (little_endian: intel == True / motorola == 0)
    if sig.is_little_endian:
        front_array.append("i")
    else:
        front_array.append("m")

    # is a unit defined for signal?
    if sig.unit.strip():
        # factor not 1.0 ?
        if float(sig.factor) != 1:
            back_array.append(_format_number(sig.factor) + "  " + sig.unit)
        # factor == 1.0
        else:
            back_array.append(sig.unit)
    # no unit defined
    else:
        # factor not 1.0 ?
        if float(sig.factor) != 1:
            back_array.append(_format_number(sig.factor) + " -")
        # factor == 1.0
        else:
            back_array.append("")
    return front_array, back_array


def set_initial_value(signal, value):
    # type: (canmatrix.Signal, typing.Union[str, float, None]) -> None
    """Read the start value of the "Signal Default" column. An empty cell keeps the default."""
    text = str(value).strip() if value is not None else ""
    if not text:
        return
    try:
        # a number of Excel is a float, whose text has the digits that dump() wrote
        signal.initial_value = signal.float_factory(text)
    except (ValueError, ArithmeticError):
        logger.warning("Start value of signal %s is not a number: '%s'", signal.name, text)


def split_multiplex_comment(comment):
    # type: (str) -> typing.Tuple[typing.Union[str, int, None], str]
    """Split the multiplex info that get_signal() writes in front of a comment from the comment."""
    if comment.startswith("Mode Signal:"):
        return "Multiplexor", comment[12:].lstrip()
    match = re.match(r"Mode +(\d+) *:", comment)
    if match:
        return int(match.group(1)), comment[match.end():]
    return None, comment
