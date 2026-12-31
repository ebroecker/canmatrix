# Copyright (c) 2019, Eduard Broecker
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

#
# this script exports scapy python files
# https://scapy.readthedocs.io/en/latest/advanced_usage.html#automotive-usage

import decimal
import json
import keyword
import logging
import re
import textwrap
import typing
from builtins import *

import canmatrix

logger = logging.getLogger(__name__)
extension = "py"


def _identifier(name):  # type: (str) -> str
    """Turn a frame or signal name into a valid Python identifier.

    Names come from the imported database and may contain arbitrary
    characters; they must never be written into the generated code verbatim.
    """
    ident = re.sub(r"\W", "_", str(name), flags=re.ASCII)
    if not ident or ident[0].isdigit() or keyword.iskeyword(ident):
        ident = "_" + ident
    return ident


def _string_literal(value):  # type: (typing.Any) -> str
    """Return a Python string literal for value."""
    return json.dumps(str(value), ensure_ascii=False)


def get_fmt(signal):  # type: (canmatrix.Signal) -> str

    if signal.is_little_endian:
        fmt = "<"
    else:
        fmt = ">"

    if signal.is_float:
        fmt += "f"
    elif signal.is_signed:
        fmt += "b"
    else:
        fmt += "B"
    return fmt

def get_fractional_digits(signal):  # type: (canmatrix.Signal) -> int
    """Return the number of decimal places that the physical values of the signal need."""
    # the decimal stubs type the exponent as Union[int, Literal['n', 'N', 'F']]
    # (NaN/Infinity); factor and offset are finite numbers, so it is an int here
    return max(0, *(-typing.cast(int, decimal.Decimal(str(number)).normalize().as_tuple().exponent)
                    for number in (signal.factor, signal.offset)))


def signal_field_line(signal):
    digits = get_fractional_digits(signal)
    return   u'SignalField("{}", default=0, start={}, size={}, scaling={}, offset={}, unit={}, fmt="{}"{}),'.format(
        _identifier(signal.name), int(signal.get_startbit(bit_numbering=1)), int(signal.size), signal.factor,
        signal.offset, _string_literal(signal.unit), get_fmt(signal),
        ", ndigits={}".format(digits) if digits > 3 else "")  # scapy rounds to 3 digits by default

def dump(db, f, **options):  # type: (canmatrix.CanMatrix, typing.IO, **typing.Any) -> None
    from canmatrix.formats import _validate_multiplex_export
    _validate_multiplex_export(db, "scapy", options)

    scapy_decoder = textwrap.dedent("""    #!/usr/bin/env python
    # -*- coding: utf-8 -*-
    from scapy.packet import Packet
    from scapy.packet import bind_layers
    from scapy.fields import *
    from scapy.layers.can import *
    """)

    for frame in db.frames:
        scapy_decoder += "class " + _identifier(frame.name) + "(SignalPacket):\n"
        scapy_decoder += "    fields_desc = [\n"

        # one such field stops the import of the whole generated module
        unsupported = [signal for signal in frame.signals if signal.is_float and signal.size != 32]
        for signal in unsupported:
            logger.warning("%s.%s is not exported, scapy only supports floats with 32 bits", frame.name, signal.name)
        signals = [signal for signal in frame.signals if signal not in unsupported]

        # is_multiplexed is equivalent to "get_multiplexer is not None" (both check
        # the same signal predicate); binding the property once lets mypy narrow it
        multiplexer = frame.get_multiplexer
        if multiplexer is not None and not frame.is_complex_multiplexed:
            scapy_decoder += u'        ' + signal_field_line(multiplexer) + '\n'
            for signal in signals:
                if signal != multiplexer and signal.mux_val is not None:
                    scapy_decoder += u'        ConditionalField(' + signal_field_line(signal) + ' lambda p: p.{} == {}),\n'.format(_identifier(multiplexer.name), int(signal.mux_val))
                elif signal != multiplexer:
                    scapy_decoder += u'        ' + signal_field_line(signal) + '\n'

        else:
            for signal in signals:
                scapy_decoder += u'        ' + signal_field_line(signal) + '\n'
        scapy_decoder += "    ]\n\n"

    for frame in db.frames:
        if frame.arbitration_id.extended:
            scapy_decoder += "bind_layers(SignalHeader, " + _identifier(frame.name) + ", identifier  = " + hex(
                frame.arbitration_id.id) + ", flags = \"extended\")\n"
        else:
            scapy_decoder += "bind_layers(SignalHeader, " + _identifier(frame.name) + ", identifier  = " + hex(
                frame.arbitration_id.id) + ")\n"

    f.write(scapy_decoder.encode("utf8"))
