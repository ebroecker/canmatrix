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

#
# this script exports sym-files from a canmatrix-object
# sym-files are the can-matrix-definitions of the Peak Systems Tools

import collections
import decimal
import io
import logging
import re
import sys
import typing
from builtins import *

import attr

from canmatrix._canmatrix import CanMatrix
from canmatrix.Frame import Frame
from canmatrix.Signal import Signal
import canmatrix.utils
from canmatrix.FloatFactory import FloatFactory

logger = logging.getLogger(__name__)


@attr.s
class ParsingError(Exception):
    line_number = attr.ib()  # type: int
    line = attr.ib()  # type: str
    message = attr.ib(default=None)  # type: typing.Optional[str]
    original = attr.ib(default=None)  # type: typing.Optional[Exception]

    def __attrs_post_init__(self):  # type: () -> None
        if self.message is None:
            self.message = self.line

        self.message = 'line {line_number}: {message}'.format(
            line_number=self.line_number,
            message=self.message
        )
        super(ParsingError, self).__init__(self.message)

    def __str__(self):  # type: () -> str
        # __attrs_post_init__ always formats message into a str
        return typing.cast(str, self.message)


@attr.s
class DuplicateMuxIdError(ParsingError):
    id = attr.ib(default=None)  # type: int
    old = attr.ib(default=None)
    new = attr.ib(default=None)

    def __attrs_post_init__(self):
        if None in (self.id, self.old, self.new):
            raise Exception('ack')

        self.message = (
            '{id:X}h already in use'
            ' (old: {old}, new: {new})'
        ).format(
            id=self.id,
            old=self.old,
            new=self.new,
        )
        super(DuplicateMuxIdError, self).__attrs_post_init__()


def format_float(f):  # type: (typing.Any) -> str
    s = str(f).upper()
    if s.endswith('.0'):
        s = s[:-2]

    if 'E' in s:
        tmp = s.split('E')
        s = '%sE%s%s' % (tmp[0], tmp[1][0], tmp[1][1:].rjust(3, '0'))

    return s.upper()


def quote(text):
    # type: (str) -> str
    """Put a text in quotes. A quote in the text gets a backslash."""
    return '"{}"'.format(str(text).replace('"', '\\"'))


def split_comment(line):
    # type: (str) -> typing.Tuple[str, str]
    """Split a line from its comment. A // inside of quotes does not start a comment."""
    for match in re.finditer(r'"(?:\\"|[^"])*?"(?=[ \t,)/]|$)|//', line):
        if match.group() == '//':
            return line[:match.start()].strip(), line[match.end():].strip()
    return line.strip(), ""


def split_fields(line):
    # type: (str) -> typing.List[str]
    """Split a line at spaces outside of quotes. The quotes around a text are removed."""
    fields = []
    # a quote without a second one, like in /u:in", belongs to the text
    for field in re.findall(r'(?:[^ \t"]|"(?:\\"|[^"])*?"(?=[ \t]|$)|")+', line):
        switch, _, text = field.partition('"')
        if text.endswith('"'):
            field = switch + text[:-1].replace('\\"', '"')
        fields.append(field)
    return fields


BASE_TYPES = ('unsigned', 'bit', 'raw', 'signed', 'float', 'double', 'char', 'string')


def text_to_raw(text, signal):
    # type: (str, canmatrix.Signal) -> int
    """Get the raw value of a signal that contains the text."""
    size = signal.size // 8
    data = text.encode('iso-8859-1', 'replace')[:size].ljust(size, b'\0')
    return int.from_bytes(data, 'little' if signal.is_little_endian else 'big')


def raw_to_text(value, signal):
    # type: (int, canmatrix.Signal) -> str
    """Get the text that a signal contains, empty if there are unprintable characters."""
    size = signal.size // 8
    data = (value % 256 ** size).to_bytes(size, 'little' if signal.is_little_endian else 'big')
    text = data.rstrip(b'\0').decode('iso-8859-1')
    return text if text.isprintable() else ""


def create_signal(db, signal, enum_name=None, type_name=None):
    # type: (canmatrix.CanMatrix, canmatrix.Signal, typing.Optional[str], typing.Optional[str]) -> str
    output = "Var=%s " % format_name(signal.name)
    if type_name or signal.type_label:
        output += (type_name or signal.type_label) + " "
    elif signal.is_float:
        output += "double " if signal.size == 64 else "float "
    elif signal.is_signed:
        output += "signed "
    else:
        output += "unsigned "

    start_bit = signal.get_startbit()
    if not signal.is_little_endian:
        # Motorola
        output += "%d,%d -m " % (start_bit, signal.size)
    else:
        output += "%d,%d " % (start_bit, signal.size)
    if signal.attributes.get('HexadecimalOutput', False):
        output += "-h "
    if len(signal.unit) > 0:
        t = signal.unit[0:16]
        if " " in t or '"' in t or "//" in t:
            t = quote(t)
        output += "/u:%s " % t
    if float(signal.factor) != 1:
        output += "/f:%s " % (format_float(signal.factor))
    if float(signal.offset) != 0:
        output += "/o:%s " % (format_float(signal.offset))

    if signal.min is not None:
        output += "/min:{} ".format(format_float(signal.min))

    if signal.max is not None:
        output += "/max:{} ".format(format_float(signal.max))

    display_decimal_places = signal.attributes.get('DisplayDecimalPlaces')
    if display_decimal_places is not None:
        output += "/p:%d " % (int(display_decimal_places))

    if len(signal.values) > 0:
        output += "/e:%s " % (get_enum_name(signal) if enum_name is None else enum_name)


    default = signal.initial_value  # type: ignore
    min_ok = signal.min is None or default >= signal.min
    max_ok = signal.max is None or default <= signal.max
    if signal.type_label == 'string':
        text = raw_to_text(int(default), signal)
        if text:
            output += '/d:"{}" '.format(text.replace('"', '\\"'))
    elif min_ok and max_ok:
        output += "/d:{} ".format(default)

    long_name = signal.attributes.get('LongName')
    if long_name is not None:
        output += '/ln:{} '.format(quote(long_name))

    output = output.rstrip()
    if signal.comment is not None and len(signal.comment) > 0:
        output += "\t// " + signal.comment.replace('\n', ' ').replace('\r', ' ')
    output += "\n"
    return output

def format_name(name):
    # type: (str) -> str
    """Put a name in quotes if it contains spaces or special characters."""
    return name if name.isidentifier() else '"{}"'.format(name)


def format_enum_values(values):  # type: (typing.Mapping[int, str]) -> str
    return ', '.join('{}={}'.format(value, quote(name)) for value, name in sorted(values.items()))


def get_enum_name(signal):  # type: (canmatrix.Signal) -> str
    if signal.enumeration is not None:
        return signal.enumeration
    # unlike other names, the name of an enum is not read with quotes
    return re.sub(r'\W', '_', signal.name)


def add_signal_enums(enum_dict, signal):
    # type: (typing.MutableMapping[str, str], canmatrix.Signal) -> typing.Tuple[typing.Optional[str], ...]
    """
    Add the value table of the signal to enum_dict.

    Return the name of the enum and, if the type of the signal is an enum, the name of
    the type. The type takes precedence on load, so it needs the values of the signal too.
    """
    if len(signal.values) == 0:
        return None, None
    enum_values = format_enum_values(signal.values)
    enum_name = add_enum(enum_dict, get_enum_name(signal), enum_values)
    if not signal.type_label or signal.type_label in BASE_TYPES:
        return enum_name, None
    return enum_name, add_enum(enum_dict, signal.type_label, enum_values)


def add_enum(enum_dict, base_name, enum_values):
    # type: (typing.MutableMapping[str, str], str, str) -> str
    """
    Add the value table to enum_dict and return the name of the enum.

    Signals can share a name but have different value tables. The name of an enum is
    unique in a .sym file, so a number is appended if the name is used by another table.
    """
    enum_name = base_name
    number = 1
    while enum_dict.setdefault(enum_name, enum_values) != enum_values:
        number += 1
        enum_name = "{}_{}".format(base_name, number)
    return enum_name


def dump(db, f, **options):  # type: (canmatrix.CanMatrix, typing.IO, **typing.Any) -> None
    """
    export canmatrix-object as .sym file (compatible to PEAK-Systems)
    """
    from canmatrix.formats import _validate_multiplex_export
    _validate_multiplex_export(db, "sym", options)

    sym_encoding = options.get('symExportEncoding', 'iso-8859-1')
    ignore_encoding_errors = options.get("ignoreEncodingErrors", "strict")

    enum_dict = {name: format_enum_values(values) for name, values in db.value_tables.items()}
    enums = "{ENUMS}\n"

    # CAN FD needs version 6, which also has other keywords for enums and the frame length
    is_version_6 = db.contains_fd
    enum_keyword = "Enum=" if is_version_6 else "enum "
    length_keyword = "Len" if is_version_6 else "DLC"

    header = """\
FormatVersion={} // Do not edit this line!
Title=\"{}\"
""".format("6.0" if is_version_6 else "5.0", db.attribute("Title", "canmatrix-Export"))
    f.write(header.encode(sym_encoding, ignore_encoding_errors))

    def send_receive(for_frame):
        return (
            for_frame.attributes.get('Sendable', 'True') == 'True',
            for_frame.attributes.get('Receivable', 'True') == 'True',
        )

    sections = collections.OrderedDict((
        ('SEND', tuple(f for f in db.frames if send_receive(f) == (True, False))),
        ('RECEIVE', tuple(f for f in db.frames if send_receive(f) == (False, True))),
        ('SENDRECEIVE', tuple(f for f in db.frames if send_receive(f) == (True, True))),
    ))

    output = '\n'

    for name, frames in sections.items():
        if len(frames) == 0:
            continue

        # Frames
        output += "{{{}}}\n\n".format(name)

        # trigger all frames
        for frame in frames:
            name = "[" + format_name(frame.name) + "]\n"

            if frame.arbitration_id.extended == 1:
                id_type = "ID=%08Xh" % frame.arbitration_id.id
            else:
                id_type = "ID=%03Xh" % frame.arbitration_id.id
            if frame.comment is not None and len(frame.comment) > 0:
                id_type += "\t// " + \
                    frame.comment.replace('\n', ' ').replace('\r', ' ')
            id_type += "\n"
            id_type += "Type={}{}\n".format(
                "FD" if frame.is_fd else "",
                "Extended" if frame.arbitration_id.extended == 1 else "Standard")

            # check if frame has multiplexed signals, a multiplexor alone is written as a normal signal
            multiplex = 0
            for signal in frame.signals:
                if signal.multiplex is not None and signal.multiplex != 'Multiplexor':
                    multiplex = 1

            if multiplex == 1:
                # search for multiplexor in frame:
                for signal in frame.signals:
                    if signal.multiplex == 'Multiplexor':
                        mux_signal = signal

                first = 0
                # find all used muxer-values
                multiplexer_list = set([a.multiplex for a in frame.signals])
                # ticker all used muxer-values only
                for i in multiplexer_list:
                    if type(i) != int:
                        continue
                    found = 0
                    mux_out = ""
                    # ticker all signals
                    for signal in frame.signals:
                        # if signal is in mux-group i
                        if signal.multiplex == i:
                            mux_out = name
                            if first == 0:
                                mux_out += id_type
                                first = 1
                            mux_out += "%s=%d\n" % (length_keyword, frame.size)
                            if frame.cycle_time != 0:
                                mux_out += "CycleTime=" + str(frame.effective_cycle_time) + "\n"

                            mux_name = frame.mux_names.get(i, mux_signal.name + "%d" % i)

                            mux_out += "Mux=" + format_name(mux_name)
                            start_bit = mux_signal.get_startbit()
                            s = str(i)
                            if len(s) > 1:
                                length = len(
                                    '{:X}'.format(int(mux_signal.calc_max()))
                                )
                                s = '{:0{}X}h'.format(i, length)
                            if not mux_signal.is_little_endian:
                                # Motorola
                                mux_out += " %d,%d %s -m" % (start_bit, mux_signal.size, s)
                            else:
                                mux_out += " %d,%d %s" % (start_bit, mux_signal.size, s)
                            if not mux_out.endswith('h'):
                                mux_out += ' '
                            if i in mux_signal.comments:
                                comment = mux_signal.comments[i]
                                if len(comment) > 0:
                                    mux_out += '\t// ' + comment
                            mux_out += "\n"
                            found = 1
                            break

                    if found == 1:
                        for signal in frame.signals:
                            if signal.multiplex == i or signal.multiplex is None:
                                mux_out += create_signal(db, signal, *add_signal_enums(enum_dict, signal))
                        output += mux_out + "\n"

            else:
                # no multiplex signals in frame, just 'normal' signals
                output += name
                output += id_type
                output += "%s=%d\n" % (length_keyword, frame.size)
                if frame.cycle_time != 0:
                    output += "CycleTime=" + str(frame.effective_cycle_time) + "\n"
                for signal in frame.signals:
                    output += create_signal(db, signal, *add_signal_enums(enum_dict, signal))
                output += "\n"
    enums += '\n'.join(sorted("{}{}({})".format(enum_keyword, *item) for item in enum_dict.items()))
    # write output file
    f.write((enums + '\n').encode(sym_encoding, ignore_encoding_errors))
    f.write(output.encode(sym_encoding, ignore_encoding_errors))


# types without a length in the section {SIGNALS} of version 6
TYPE_LENGTHS = {'bit': '1', 'char': '8', 'float': '32', 'double': '64'}


def get_signal_definitions(text):
    # type: (str) -> typing.Dict[str, typing.Tuple[typing.List[str], str]]
    """Read the section {SIGNALS} of version 6, which can also follow the frames.

    :return: name of the signal -> (type, length and switches, comment)"""
    definitions = {}
    in_signals = False
    for line in text.splitlines():
        line = line.strip()
        if line.startswith('{'):
            in_signals = line.startswith('{SIGNALS}')
        elif in_signals and line.startswith('Sig='):
            line, comment = split_comment(line[4:])
            try:
                fields = split_fields(line)
                if fields[1] in TYPE_LENGTHS:
                    fields.insert(2, TYPE_LENGTHS[fields[1]])
            except (IndexError, ValueError):
                # the frames that use the signal add the load error
                continue
            definitions[fields[0]] = (fields[1:], comment)
    return definitions


def load(f, **options):  # type: (typing.IO, **typing.Any) -> canmatrix.CanMatrix
    if 'symImportEncoding' in options:
        sym_import_encoding = options["symImportEncoding"]
    else:
        sym_import_encoding = 'iso-8859-1'

    calc_min_for_none = options.get('calc_min_for_none')
    calc_max_for_none = options.get('calc_max_for_none')
    float_factory = FloatFactory.get_float_factory()

    class Mode(object):
        glob, enums, send, sendReceive, receive, signals = list(range(6))
    mode = Mode.glob

    frame_name = ""
    frame = None

    db = CanMatrix()
    db.add_frame_defines("Receivable", 'BOOL False True')
    db.add_frame_defines("Sendable", 'BOOL False True')
    db.add_signal_defines("HexadecimalOutput", 'BOOL False True')
    db.add_signal_defines("DisplayDecimalPlaces", 'INT 0 65535')
    db.add_signal_defines("LongName", 'STR')

    content = f.read()
    signal_definitions = get_signal_definitions(content.decode(sym_import_encoding))
    f = io.BytesIO(content)

    for line_count, raw_line in enumerate(f, 1):
        try:
            line = raw_line.decode(sym_import_encoding).strip()
            # ignore empty line:
            if line.__len__() == 0:
                continue
            if line[0:6] == "Title=":
                title = line[6:].strip('"')
                db.add_global_defines("Title", "STRING")
                db.global_defines['Title'].set_default("canmatrix-Export")
                db.add_attribute("Title", title)
            # switch mode:
            if line[0:7] == "{ENUMS}":
                mode = Mode.enums
                continue
            if line.startswith("{SIGNALS}"):
                mode = Mode.signals
                continue
            if line[0:6] == "{SEND}":
                mode = Mode.send
                continue
            if line[0:13] == "{SENDRECEIVE}":
                mode = Mode.sendReceive
                continue
            if line[0:9] == "{RECEIVE}":
                mode = Mode.receive
                continue

            if mode == Mode.glob:
                # just ignore headers...
                continue
            elif mode == Mode.enums:
                line = split_comment(line)[0]
                if line.lower().startswith('enum'):
                    while not line[5:].strip().endswith(')'):
                        if sys.version_info > (3, 0):  # is there a clean way to to it?
                            next_line = f.readline().decode(sym_import_encoding)
                        else:
                            next_line = next(f).decode(sym_import_encoding)
                        if next_line == "":
                            raise EOFError("Reached EOF before finding terminator for enum :\"{}\"".format(line))
                        line += split_comment(next_line)[0]
                    temp_array = line[5:].strip().rstrip(')').split('(', 1)
                    val_table_name = temp_array[0]
                    # \" is a quote in a name, unless the next value or the end follows
                    values = re.sub(r'\\"(?!\s*(?:,\s*[-.\w]+\s*=\s*"|,?\s*$))', '\0', temp_array[1])
                    split = canmatrix.utils.quote_aware_comma_split(values)
                    temp_array = [s.rstrip(',') for s in split]
                    temp_val_table = {}
                    for entry in filter(None, temp_array):
                        value, _, value_name = entry.partition('=')
                        value_name = value_name.replace('"', '').replace('\0', '"')
                        temp_val_table[value.strip()] = value_name.strip()
                    db.add_value_table(val_table_name, temp_val_table)

            elif mode in {Mode.send, Mode.sendReceive, Mode.receive}:
                # frame is created by the preceding [frame] header line; mypy
                # cannot track this across loop iterations. On malformed input
                # (signal/property line before any header) frame is still None
                # and the resulting AttributeError is caught by the per-line
                # handler below and recorded in db.load_errors (unchanged).
                frame = typing.cast(Frame, frame)
                if line.startswith('['):
                    multiplexor = None  # type: typing.Optional[int]
                    # found new frame:
                    if frame_name != line.replace('[', '').replace(']', '').replace('"', '').strip():
                        frame_name = line.replace('[', '').replace(']', '').replace('"', '').strip()
                        # TODO: CAMPid 939921818394902983238
                        if frame is not None:
                            if len(frame.mux_names) > 0:
                                # TODO(#1107): signal_by_name can return None here when a
                                # Mux line failed after registering mux_names; the per-line
                                # handler below contains the AttributeError (frame dropped,
                                # error recorded) -- semantics pending owner decision, see PR.
                                mux_signal = frame.signal_by_name(frame.name + "_MUX")
                                mux_signal.values = frame.mux_names  # type: ignore[union-attr]
                            db.add_frame(frame)

                        frame = Frame(frame_name)

                        frame.add_attribute(
                            'Receivable',
                            mode in {Mode.receive, Mode.sendReceive}
                        )
                        frame.add_attribute(
                            'Sendable',
                            mode in {Mode.send, Mode.sendReceive}
                        )

                # key value:
                elif line.startswith(('Var', 'Mux', 'Sig')):
                    tmp_mux = line[:3]
                    line = line[4:]
                    # comment = ""
                    index_offset = 1
                    if tmp_mux == "Mux":
                        index_offset = 0
                    line, comment = split_comment(line)
                    temp_array = split_fields(line)
                    sig_name = temp_array[0]
                    if tmp_mux == "Sig":
                        # version 6: only the start bit is given here
                        fields, signal_comment = signal_definitions[sig_name]
                        comment = comment or signal_comment
                        position = "{},{}".format(temp_array[1] if len(temp_array) > 1 else 0, fields[1])
                        temp_array = [sig_name, fields[0], position] + fields[2:]

                    is_float = False
                    is_ascii = False
                    enumeration = None

                    if tmp_mux == "Mux":
                        is_signed = False
                    elif index_offset != 1 :
                        is_signed = True
                    else:
                        is_signed = False

                        type_label = temp_array[1]

                        if type_label == 'unsigned':
                            pass
                        elif type_label == 'bit':
                            pass
                        elif type_label == 'raw':
                            pass
                        elif type_label == 'signed':
                            is_signed = True
                        elif type_label in ['float', 'double']:
                            is_float = True
                        elif type_label in ['char', 'string']:
                            is_ascii = True
                        elif type_label in db.value_tables.keys():
                            enumeration = type_label
                        else:
                            raise ValueError('Unknown type \'{}\' found'.format(type_label))

                    start_bit = int(temp_array[index_offset + 1].split(',')[0])
                    signal_length = int(temp_array[index_offset + 1].split(',')[1])
                    intel = True
                    unit = ""
                    factor = 1  # type: typing.Union[int, str]
                    max_value = None
                    min_value = None
                    long_name = None
                    start_value = None
                    offset = 0  # type: typing.Union[int, str]
                    value_table_name = None
                    hexadecimal_output = False
                    display_decimal_places = None

                    if tmp_mux == "Mux":
                        multiplexor_str = temp_array[2]
                        if multiplexor_str[-1] == 'h':
                            multiplexor = int(multiplexor_str[:-1], 16)
                        else:
                            multiplexor = int(multiplexor_str)
                        if multiplexor in frame.mux_names:
                            raise DuplicateMuxIdError(
                                id=multiplexor,
                                old=frame.mux_names[multiplexor],
                                new=sig_name,
                                line_number=line_count,
                                line=line,
                            )
                        frame.mux_names[multiplexor] = sig_name
                        # switches follow the name, the start bit and length
                        # and the multiplexer value
                        index_offset = 1

                    for switch in temp_array[index_offset + 2:]:
                        if switch == "-m":
                            intel = False
                        elif switch == "-h":
                            hexadecimal_output = True
                        elif switch.startswith('/'):
                            s = switch[1:].split(':', 1)
                            if s[0] == 'u':
                                unit = s[1]
                            elif s[0] == 'f':
                                factor = s[1]
                            elif s[0] == 'd':
                                start_value = s[1]
                            elif s[0] == 'p':
                                display_decimal_places = s[1]
                            elif s[0] == 'o':
                                offset = s[1]
                            elif s[0] == 'e':
                                value_table_name = s[1]
                            elif s[0] == 'max':
                                max_value = s[1]
                            elif s[0] == 'min':
                                min_value = s[1]
                            elif s[0] == 'ln':
                                long_name = s[1]
    #                                               else:
    #                                                       print switch
    #                                       else:
    #                                               print switch
                    if tmp_mux == "Mux":
                        signal = frame.signal_by_name(frame_name + "_MUX")
                        if signal is None:
                            extras = {}
                            if calc_min_for_none is not None:
                                extras['calc_min_for_none'] = calc_min_for_none
                            if calc_max_for_none is not None:
                                extras['calc_max_for_none'] = calc_max_for_none
                            # if float_factory is not None:
                            #     extras['float_factory'] = float_factory

                            signal = Signal(
                                frame_name + "_MUX",
                                start_bit=int(start_bit),
                                size=int(signal_length),
                                is_little_endian=intel,
                                is_signed=is_signed,
                                is_float=is_float,
                                is_ascii=is_ascii,
                                factor=factor,
                                offset=offset,
                                unit=unit,
                                multiplex='Multiplexor',
                                comment=comment,
                                **extras)
                            if min_value is not None:
                                signal.min = float_factory(min_value)
                            if max_value is not None:
                                signal.max = float_factory(max_value)
                            # signal.add_comment(comment)
                            if intel is False:
                                # motorola set/convert start bit
                                signal.set_startbit(start_bit)
                            frame.add_signal(signal)
                        # multiplexor was parsed to int in the Mux block above (same
                        # line, same tmp_mux guard); mypy cannot correlate the blocks.
                        signal.comments[typing.cast(int, multiplexor)] = comment

                    else:
                        # signal = Signal(sigName, startBit, signalLength, intel, is_signed, factor, offset, min, max, unit, "", multiplexor)
                        extras = {}
                        if calc_min_for_none is not None:
                            extras['calc_min_for_none'] = calc_min_for_none
                        if calc_max_for_none is not None:
                            extras['calc_max_for_none'] = calc_max_for_none
                        # if float_factory is not None:
                        #     extras['float_factory'] = float_factory

                        signal = Signal(
                            sig_name,
                            start_bit=int(start_bit),
                            size=int(signal_length),
                            is_little_endian=intel,
                            is_signed=is_signed,
                            is_float=is_float,
                            is_ascii=is_ascii,
                            factor=factor,
                            offset=offset,
                            unit=unit,
                            multiplex=multiplexor,
                            comment=comment,
                            type_label=type_label,
                            enumeration=enumeration,
                            **extras)
                        if min_value is not None:
                            signal.min = float_factory(min_value)
                        if max_value is not None:
                            signal.max = float_factory(max_value)
                        if intel is False:
                            # motorola set/convert start bit
                            signal.set_startbit(start_bit)
                        if value_table_name is not None:
                            signal.values = db.value_tables[value_table_name]
                            signal.enumeration = value_table_name
                        if enumeration is not None:
                            signal.values = db.value_tables[enumeration]
                            signal.enumeration = value_table_name
                        # signal.add_comment(comment)
                        # ... (1 / ...) because this somehow made 59.8/0.1 be 598.0 rather than 597.9999999999999
                        if start_value is not None:
                            # older exports have /d:0.0 if there is no text
                            initial_value = start_value  # type: typing.Union[str, int]
                            if type_label == 'string' and start_value != "0.0":
                                initial_value = text_to_raw(start_value, signal)
                            signal.initial_value = float_factory(initial_value)
                        frame.add_signal(signal)
                    if long_name is not None:
                        signal.add_attribute("LongName", long_name)
                    if hexadecimal_output:
                        signal.add_attribute("HexadecimalOutput", str(True))
                    if display_decimal_places is not None:
                        signal.add_attribute("DisplayDecimalPlaces", display_decimal_places)
                    # variable processing
                elif line.startswith('ID'):
                    comment = ""
                    if '//' in line:
                        split = line.split('//', 1)
                        comment = split[1].strip()
                        line = split[0].strip()
                    frame.arbitration_id.id = int(line.split('=')[1].strip()[:-1], 16)
                    frame.add_comment(comment)
                elif line.startswith('Type'):
                    frame_type = line.split('=')[1].strip()
                    if frame_type.startswith(("Extended", "FDExtended")):
                        frame.arbitration_id.extended = True
                    frame.is_fd = frame_type.startswith("FD")
                elif line.startswith(('DLC', 'Len')):
                    frame.size = int(line.split('=')[1])

                elif line.startswith('CycleTime'):
                    # the time can be followed by the switch -p
                    frame.cycle_time = int(line.split('=')[1].split()[0])
                #        else:
                #                print line
                # else:
                #        print "Unrecognized line: " + l + " (%d) " % i
        except Exception as e:
            if not isinstance(e, ParsingError):
                ParsingError(
                    message=str(e),
                    line_number=line_count,
                    line=line,
                    original=e,
                )

            db.load_errors.append(e)

            logger.error("Error decoding line %d" % line_count)
            logger.error(line)
    # TODO: CAMPid 939921818394902983238
    if frame is not None:
        if len(frame.mux_names) > 0:
            # TODO(#1107): signal_by_name can return None here when a Mux line
            # failed after registering mux_names -- the AttributeError escapes
            # load() and aborts the import (crash site) -- semantics pending
            # owner decision, see PR text.
            mux_signal = frame.signal_by_name(frame.name + "_MUX")
            mux_signal.values = frame.mux_names  # type: ignore[union-attr]
        db.add_frame(frame)

    return db
