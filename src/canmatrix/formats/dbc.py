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
# this script exports dbc-files from a canmatrix-object
# dbc-files are the can-matrix-definitions of the CANoe (Vector Informatic)

import collections
import copy
import decimal
import logging
import math
import re
import typing
from builtins import *

from canmatrix._canmatrix import CanMatrix
from canmatrix.Frame import Frame
from canmatrix.Signal import Signal
from canmatrix.Ecu import Ecu
from canmatrix.ArbitrationId import ArbitrationId
import canmatrix.utils
from canmatrix.FloatFactory import FloatFactory
from canmatrix.exceptions import MultiplexValidationError, ParseError

logger = logging.getLogger(__name__)


def normalize_name(name, whitespace_replacement):  # type: (str, str) -> str
    name = re.sub(r'\s+', whitespace_replacement, name)

    if ' ' in name:
        name = '"' + name + '"'

    return name


def format_float(f):  # type: (typing.Any) -> str
    s = str(f).upper()
    if s.endswith('.0'):
        s = s[:-2]

    if 'E' in s:
        tmp = s.split('E')
        s = '%sE%s%s' % (tmp[0], tmp[1][0], tmp[1][1:].rjust(3, '0'))

    return s.upper()


def _map_zero_bounds_to_none(signal):
    # type: (Signal) -> None
    """Apply the dbc [0|0] bounds convention on import.

    dbc mandates numeric [min|max] in every SG_ line; dump() exports signals
    without limits with 0 on the unset bound(s). Reading [0|0] back as None
    (owner decision, #1119 round 5.5 point 3) keeps export/import roundtrips
    consistent and matches common tool behavior. A genuinely intended [0|0]
    range is indistinguishable from "unset" in dbc and is treated as unset.
    """
    if signal.min == 0 and signal.max == 0:
        signal.min = None
        signal.max = None


# values of VFrameFormat, if the attribute is a number and no enumeration
FRAME_FORMATS = {
    0: "StandardCAN",
    1: "ExtendedCAN",
    3: "J1939PG",
    14: "StandardCAN_FD",
    15: "ExtendedCAN_FD",
}


def _get_frame_format(frame, db):  # type: (Frame, CanMatrix) -> str
    """Get the name of the frame format from the attribute or its default."""
    frame_format = frame.attribute("VFrameFormat", db=db) or ""
    try:
        return FRAME_FORMATS.get(int(frame_format), "")
    except ValueError:
        return frame_format


def _set_frame_format(frame, db):  # type: (Frame, CanMatrix) -> None
    if frame.is_j1939 and not frame.is_fd:
        frame_format = "J1939PG"
    else:
        frame_format = "ExtendedCAN" if frame.arbitration_id.extended else "StandardCAN"
        if frame.is_fd:
            frame_format += "_FD"
    if db.frame_defines["VFrameFormat"].type in ("INT", "HEX"):
        frame_format = next(str(number) for number, name in FRAME_FORMATS.items() if name == frame_format)
    frame.add_attribute("VFrameFormat", frame_format)


def _multiplexer_marker_value(signal):
    if signal.mux_val is not None:
        return int(signal.mux_val)
    for condition in signal.get_multiplexer_conditions():
        if condition.value_ranges:
            return condition.value_ranges[0][0]
    raise MultiplexValidationError(
        "Signal {} has no multiplexer marker value".format(signal.name))


def _multiplexer_marker(signal):
    conditions = signal.get_multiplexer_conditions()
    if signal.is_multiplexer:
        if not conditions:
            return "M "
        return "m{}M ".format(_multiplexer_marker_value(signal))
    if conditions or signal.mux_val is not None:
        return "m{} ".format(_multiplexer_marker_value(signal))
    return ""


def escape_quotes(text):  # type: (str) -> str
    return text.replace('"', '\\"')


def unescape_quotes(text):  # type: (str) -> str
    return text.replace('\\"', '"')


def check_define(define):  # type: (canmatrix.Define) -> None
    # check if define is compatible with dbc. else replace by STRING
    if define.type not in ["ENUM", "STRING", "INT", "HEX", "FLOAT"]:
        logger.warning("dbc export of attribute type %s not supported; replaced by STRING", define.type)
        define.definition = "STRING"
        define.type = "STRING"


def create_define(data_type, define, define_type, defaults):
    # type: (str, canmatrix.Define, str, typing.MutableMapping[str, str]) -> str
    check_define(define)
    define_string = "BA_DEF_ " + define_type
    define_string += ' "' + data_type + '" '
    define_string += define.definition + ';\n'

    if data_type not in defaults and define.defaultValue is not None:
        if define.type == "ENUM" or define.type == "STRING":
            defaults[data_type] = '"' + escape_quotes(define.defaultValue) + '"'
        else:
            defaults[data_type] = define.defaultValue
    return define_string


def create_attribute_string(attribute, attribute_class, name, value, is_string):
    # type: (str, str, str, typing.Any, bool) -> str
    if is_string:
        value = '"' + escape_quotes(value) + '"'
    elif value is None:
        value = '""'

    attribute_string = 'BA_ "' + attribute + '" ' + attribute_class + ' ' + name + ' ' + str(value) + ';\n'
    return attribute_string


def create_comment_string(comment_class, comment_ident, comment, export_encoding, export_comment_encoding, ignore_encoding_errors):
    # type: (str, str, str, str, str, str) -> bytes
    if len(comment) == 0:
        return b""
    comment_string = ("CM_ " + comment_class + " " + comment_ident + ' "').encode(export_encoding, 'ignore')
    comment_string += comment.replace('"', '\\"').encode(export_comment_encoding, 'ignore')
    comment_string += '";\n'.encode(export_encoding, ignore_encoding_errors)
    return comment_string


def replace_ecu_names(db, new_names):
    # type: (canmatrix.CanMatrix, typing.Mapping[str, str]) -> None
    # frames, signals and environment variables refer to ecus by name
    for frame in db.frames:
        frame.transmitters = [new_names.get(name, name) for name in frame.transmitters]
        for signal in frame.signals:
            signal.receivers = [new_names.get(name, name) for name in signal.receivers]
    for env_var in db.env_vars.values():
        env_var["accessNodes"] = [new_names.get(name, name) for name in env_var["accessNodes"]]


def dump(in_db, f, **options):
    # type: (canmatrix.CanMatrix, typing.IO, **typing.Any) -> None
    # create copy because export changes database
    db = copy.deepcopy(in_db)
    for frame in db.frames:
        if any(
            signal.is_multiplexer or signal.mux_val is not None or signal.get_multiplexer_conditions()
            for signal in frame.signals
        ):
            frame.validate_multiplexing()

    dbc_export_encoding = options.get("dbcExportEncoding", 'iso-8859-1')
    dbc_export_comment_encoding = options.get("dbcExportCommentEncoding",  dbc_export_encoding)
    compatibility = options.get('compatibility', True)
    dbc_unique_signal_names_per_frame = options.get("dbcUniqueSignalNames", compatibility)
    ignore_encoding_errors= options.get("ignoreEncodingErrors",  "ignore")
    write_val_table = options.get("writeValTable", True)

    whitespace_replacement = options.get("whitespaceReplacement", '_')
    if whitespace_replacement in ['', None] or {' ', '\t'}.intersection(whitespace_replacement):
        logger.warning("Settings may result in whitespace in DBC variable names.  This is not supported by the DBC format.")

    if db.contains_fd and db.contains_j1939:
        db.add_frame_defines("VFrameFormat",
                             'ENUM  "StandardCAN","ExtendedCAN","reserved","J1939PG","reserved","reserved","reserved","reserved","reserved","reserved","reserved","reserved","reserved","reserved","StandardCAN_FD","ExtendedCAN_FD"')
        logger.warning("dbc export not fully compatible to candb, because both J1939 and CAN_FD frames are defined")

    elif db.contains_fd:
        db.add_global_defines("BusType", "STRING")
        db.add_attribute("BusType", "CAN FD")
        db.add_frame_defines("VFrameFormat", 'ENUM  "StandardCAN","ExtendedCAN","reserved","reserved","reserved","reserved","reserved","reserved","reserved","reserved","reserved","reserved","reserved","reserved","StandardCAN_FD","ExtendedCAN_FD"')
    elif db.contains_j1939:
        db.add_global_defines("ProtocolType", "STRING")
        db.add_attribute("ProtocolType", "J1939")
        db.add_frame_defines("VFrameFormat", 'ENUM  "StandardCAN","ExtendedCAN","reserved","J1939PG"')

    if db.contains_fd or db.contains_j1939:
        for frame in db.frames:
            _set_frame_format(frame, db)

    db.enum_attribs_to_keys()

    # free signals are in special frame in dbc...
    free_signals_dummy_frame = db.frame_by_name("VECTOR__INDEPENDENT_SIG_MSG")
    if free_signals_dummy_frame is None and len(db.signals) > 0:
        free_signals_dummy_frame = Frame("VECTOR__INDEPENDENT_SIG_MSG")
        db.add_frame(free_signals_dummy_frame)
    if free_signals_dummy_frame is not None:
        # set arbitration id manualy, constructor would not allow this special id
        free_signals_dummy_frame.arbitration_id.extended = True
        free_signals_dummy_frame.arbitration_id.id = 0x40000000
        # signals is a list at runtime (attrs factory=list); MutableSequence has no __add__
        free_signals_dummy_frame.signals = list(free_signals_dummy_frame.signals) + list(db.signals)

    # shorten long environment variable names
    for env_var_name in copy.deepcopy(db.env_vars):
        if len(env_var_name) > 32:
            db.add_env_attribute(env_var_name, "SystemEnvVarLongSymbol", env_var_name)
            db.env_vars[env_var_name[:32]] = db.env_vars.pop(env_var_name)
            db.add_env_defines("SystemEnvVarLongSymbol", "STRING")

    new_symbols = "".join("    " + symbol + "\n" for symbol in db.new_symbols)
    header = "VERSION \"created by canmatrix\"\n\n\nNS_ :\n" + new_symbols + "\nBS_:\n\n"
    f.write(header.encode(dbc_export_encoding, ignore_encoding_errors))

    # ECUs
    f.write("BU_: ".encode(dbc_export_encoding, ignore_encoding_errors))

    used_ecu_names = {ecu.name for ecu in db.ecus}
    short_ecu_names = {}  # type: typing.Dict[str, str]
    for ecu in db.ecus:
        # fix long ecu names:
        if len(ecu.name) > 32:
            short_name = ecu.name[0:32]
            suffix = 0
            while short_name in used_ecu_names:
                short_name = "{}_{:04d}".format(ecu.name[0:27], suffix)
                suffix += 1
            used_ecu_names.add(short_name)
            short_ecu_names[ecu.name] = short_name
            ecu.add_attribute("SystemNodeLongSymbol",  ecu.name)
            ecu.name = short_name
            db.add_ecu_defines("SystemNodeLongSymbol", "STRING")

        f.write((ecu.name + " ").encode(dbc_export_encoding, ignore_encoding_errors))

    f.write("\n\n".encode(dbc_export_encoding, ignore_encoding_errors))

    replace_ecu_names(db, short_ecu_names)

    if write_val_table:
        # ValueTables
        for table in sorted(db.value_tables):
            f.write(("VAL_TABLE_ " + table).encode(dbc_export_encoding, ignore_encoding_errors))
            for row in db.value_tables[table]:
                description = str(db.value_tables[table][row]).replace('"', '\\"')
                f.write(' {} "{}"'.format(str(row), description).encode(dbc_export_encoding, ignore_encoding_errors))
            f.write(";\n".encode(dbc_export_encoding, ignore_encoding_errors))
        f.write("\n".encode(dbc_export_encoding, ignore_encoding_errors))

    output_names = collections.defaultdict(dict)  # type: typing.Dict[canmatrix.Frame, typing.Dict[canmatrix.Signal, str]]

    # the define has to exist before the attributes of the first signal are set
    start_value_define = db.signal_defines.get("GenSigStartValue")
    # Signals without min/max limits need two accommodations (owner decision,
    # #1119 round 5.5 point 3):
    # * dbc mandates numeric [min|max] bounds in every SG_ line, so an unset
    #   bound is exported as 0 (SG_ writer below); load() maps [0|0] back to
    #   None, which keeps the roundtrip consistent.
    # * such signals get no GenSigStartValue export, consistent with the #1113
    #   decision for the other formats (the attribute write is protected
    #   transitively via utils.start_value_is_exported); they also never
    #   trigger the define below.
    signals_without_limits = [
        signal for frame in db.frames for signal in frame.signals
        if signal.min is None or signal.max is None
    ]
    if signals_without_limits:
        logger.warning(
            "dbc export: %d signal(s) without min/max limits are exported with 0 for the "
            "unset bound(s) and get no GenSigStartValue export: %s",
            len(signals_without_limits),
            ", ".join(signal.name for signal in signals_without_limits[:5]))
    if any(signal.min is not None and signal.max is not None
           and (signal.phys2raw(None) != 0
                or canmatrix.utils.start_value_is_exported(signal, start_value_define))
           for frame in db.frames for signal in frame.signals):
        db.add_signal_defines("GenSigStartValue", 'FLOAT 0 100000000000')

    for frame in db.frames:
        # fix long frame names , warn if the frame name exceeds 32 characters
        if len(frame.name) > 32:
            frame.add_attribute("SystemMessageLongSymbol", frame.name)
            logger.warning("Frame %s name exceeds 32 characters, consider updating the frame name within"
                           " character limit(Max 32 characters) ", frame.name)
            frame.name = frame.name[0:32]
            db.add_frame_defines("SystemMessageLongSymbol", "STRING")

        # fix long signal names, warn if the signal name exceeds 32 characters
        renamed_signals = {}
        for s in frame.signals:
            old_name = s.name
            if len(s.name) > 32:
                s.add_attribute("SystemSignalLongSymbol", s.name)
                logger.warning("Signal %s::%s name exceeds 32 characters, consider updating the signal name "
                               "within the character limit(Max 32 characters)", frame.name, s.name)
                s.name = s.name[0:32]
                db.add_signal_defines("SystemSignalLongSymbol", "STRING")
            if s.name != old_name:
                renamed_signals[old_name] = s.name
        for s in frame.signals:
            if s.muxer_for_signal in renamed_signals:
                s.muxer_for_signal = renamed_signals[s.muxer_for_signal]
            for condition in s.multiplexer_conditions:
                if condition.parent in renamed_signals:
                    condition.parent = renamed_signals[condition.parent]

        normalized_names = collections.OrderedDict((
            (s, normalize_name(s.name, whitespace_replacement))
            for s in frame.signals
        ))

        # remove "-" from frame names
        if compatibility:
            frame.name = re.sub("[^A-Za-z0-9]", whitespace_replacement, frame.name)
            if frame.name[0].isdigit():
                frame.name = "_" + frame.name

        duplicate_signal_totals = collections.Counter(normalized_names.values())
        duplicate_signal_counter = collections.Counter()  # type: typing.Counter[str]

        numbered_names = collections.OrderedDict()  # type: ignore

        if frame is not free_signals_dummy_frame:
            canmatrix.utils.set_cycle_time_attribute(frame, "GenMsgCycleTime", db)

        for signal in frame.signals:
            canmatrix.utils.set_cycle_time_attribute(signal, "GenSigCycleTime", db)
            if "GenSigStartValue" in db.signal_defines:
                if canmatrix.utils.start_value_is_exported(signal, db.signal_defines["GenSigStartValue"]):
                    signal.add_attribute("GenSigStartValue", signal.phys2raw(None))
                        
            name = normalized_names[signal]
            if compatibility:
                name = re.sub("[^A-Za-z0-9]", whitespace_replacement, name)
                if name[0].isdigit():
                    name = whitespace_replacement + name
            duplicate_signal_counter[name] += 1
            if dbc_unique_signal_names_per_frame and duplicate_signal_totals[name] > 1:
                # TODO: pad to 01 in case of 10+ instances, for example?
                name += str(duplicate_signal_counter[name] - 1)
            output_names[frame][signal] = name

    if len(db.frames) > 0:
        if max([x.cycle_time for x in db.frames]) > 0:
            db.add_frame_defines("GenMsgCycleTime", 'INT 0 65535')
        if len([s for fr in db.frames for s in fr.signals]) > 0:
            if max([x.cycle_time for y in db.frames for x in y.signals]) > 0:
                db.add_signal_defines("GenSigCycleTime", 'INT 0 65535')



    # Frames
    for frame in db.frames:
        if len(frame.transmitters) == 0:
            frame.add_transmitter("Vector__XXX")

        f.write(
            ("BO_ %d " %
             frame.arbitration_id.to_compound_integer() +
             frame.name +
             ": %d " %
             frame.size +
             frame.transmitters[0] +
             "\n").encode(dbc_export_encoding, ignore_encoding_errors))

        duplicate_signal_totals = collections.Counter(
            normalize_name(s.name, whitespace_replacement) for s in frame.signals
        )
        duplicate_signal_counter = collections.Counter()
        for signal in frame.signals:
            signal_line = " SG_ " + output_names[frame][signal] + " "
            signal_line += _multiplexer_marker(signal)

            start_bit = signal.get_startbit(bit_numbering=1)

            if signal.is_signed:
                sign = '-'
            else:
                sign = '+'
            signal_line += (": %d|%d@%d%c" %
                            (start_bit,
                             signal.size,
                             signal.is_little_endian,
                             sign))
            signal_line += " (%s,%s)" % (format_float(signal.factor), format_float(signal.offset))
            # dbc mandates numeric bounds; an unset min/max is exported as 0 (warning
            # above) and mapped back to None on import, see _map_zero_bounds_to_none()
            signal_line += " [{}|{}]".format(
                format_float(signal.min if signal.min is not None else 0),
                format_float(signal.max if signal.max is not None else 0))
            signal_line += ' "'

            if signal.unit is None:
                signal.unit = ""
            signal_line += escape_quotes(signal.unit)
            signal_line += '" '

            if len(signal.receivers) == 0:
                signal.add_receiver('Vector__XXX')
            signal_line += ','.join(signal.receivers) + "\n"
            f.write(signal_line.encode(dbc_export_encoding, ignore_encoding_errors))

        f.write("\n".encode(dbc_export_encoding, ignore_encoding_errors))
    f.write("\n".encode(dbc_export_encoding, ignore_encoding_errors))

    # second Sender:
    for frame in db.frames:
        if len(frame.transmitters) > 1:
            f.write(("BO_TX_BU_ %d : %s;\n" % (frame.arbitration_id.to_compound_integer(), ','.join(frame.transmitters))).encode(dbc_export_encoding, ignore_encoding_errors))

    # environment variables, before the attributes and values that refer to them
    for env_var_name in db.env_vars:
        env_var = db.env_vars[env_var_name]
        f.write(("EV_ {0} : {1} [{2}|{3}] \"{4}\" {5} {6} {7} {8};\n".format(
            env_var_name, env_var["varType"], env_var["min"],
            env_var["max"], env_var["unit"], env_var["initialValue"],
            env_var["evId"], env_var["accessType"],
            ",".join(env_var["accessNodes"]))).encode(dbc_export_encoding, ignore_encoding_errors))

    # frame comments
    # wow, there are dbcs where comments are encoded with other coding than rest of dbc...
    for frame in db.frames:
        if frame.comment:
            f.write(create_comment_string("BO_", "%d " % frame.arbitration_id.to_compound_integer(), frame.comment, dbc_export_encoding, dbc_export_comment_encoding, dbc_export_encoding))
    f.write("\n".encode(dbc_export_encoding, ignore_encoding_errors))

    # signal comments
    for frame in db.frames:
        for signal in frame.signals:
            if signal.comment:
                name = output_names[frame][signal]
                f.write(create_comment_string(
                    "SG_",
                    "%d " % frame.arbitration_id.to_compound_integer() + name,
                    signal.comment,
                    dbc_export_encoding,
                    dbc_export_comment_encoding, dbc_export_encoding))
    f.write("\n".encode(dbc_export_encoding, ignore_encoding_errors))

    # ecu comments
    for ecu in db.ecus:
        if ecu.comment:
            f.write(create_comment_string("BU_", ecu.name, ecu.comment, dbc_export_encoding,
                                          dbc_export_comment_encoding, dbc_export_encoding))
    f.write("\n".encode(dbc_export_encoding, ignore_encoding_errors))

    # an attribute without a define would make the file invalid
    for add_defines, elements in [(db.add_global_defines, [db]), (db.add_ecu_defines, db.ecus),
                                  (db.add_frame_defines, db.frames),
                                  (db.add_signal_defines, [signal for frame in db.frames for signal in frame.signals])]:
        # all four collections above hold objects with .attributes; mypy joins their element types to object
        for element in typing.cast(typing.Iterable[typing.Any], elements):
            for attrib in element.attributes:
                add_defines(attrib, "STRING")

    defaults = {}  # type: typing.Dict[str, str]

    # write defines
    for (data_type, define) in sorted(list(db.frame_defines.items())):
        f.write(create_define(data_type, define, "BO_", defaults).encode(dbc_export_encoding, 'replace'))

    for (data_type, define) in sorted(list(db.signal_defines.items())):
        f.write(create_define(data_type, define, "SG_", defaults).encode(dbc_export_encoding, 'replace'))

    for (data_type, define) in sorted(list(db.ecu_defines.items())):
        f.write(create_define(data_type, define, "BU_", defaults).encode(dbc_export_encoding, 'replace'))

    for (data_type, define) in sorted(list(db.env_defines.items())):
        f.write(create_define(data_type, define, "EV_", defaults).encode(dbc_export_encoding, 'replace'))

    for (data_type, define) in sorted(list(db.global_defines.items())):
        f.write(create_define(data_type, define, "", defaults).encode(dbc_export_encoding, 'replace'))

    for define_name in sorted(defaults):
        f.write(('BA_DEF_DEF_ "' + define_name + '" ').encode(dbc_export_encoding, ignore_encoding_errors) +
                defaults[define_name].encode(dbc_export_encoding, 'replace') + ';\n'.encode(dbc_export_encoding, ignore_encoding_errors))

    # ecu-attributes:
    for ecu in db.ecus:
        for attrib, val in sorted(ecu.attributes.items()):
            f.write(create_attribute_string(attrib, "BU_", ecu.name, val, db.ecu_defines[attrib].type == "STRING").encode(dbc_export_encoding, ignore_encoding_errors))
    f.write("\n".encode(dbc_export_encoding, ignore_encoding_errors))

    # global-attributes:
    for attrib, val in sorted(db.attributes.items()):
        f.write(create_attribute_string(attrib, "", "", val, db.global_defines[attrib].type == "STRING").encode(
            dbc_export_encoding, ignore_encoding_errors))
    f.write("\n".encode(dbc_export_encoding, ignore_encoding_errors))

    # messages-attributes:
    for frame in db.frames:
        for attrib, val in sorted(frame.attributes.items()):
            f.write(create_attribute_string(attrib, "BO_", str(frame.arbitration_id.to_compound_integer()), val, db.frame_defines[attrib].type == "STRING").encode(dbc_export_encoding, ignore_encoding_errors))
    f.write("\n".encode(dbc_export_encoding, ignore_encoding_errors))

    # signal-attributes:
    for frame in db.frames:
        for signal in frame.signals:
            for attrib, val in sorted(signal.attributes.items()):
                name = output_names[frame][signal]
                if isinstance(val, float):
                    val = format_float(val)
                if attrib in db.signal_defines:
                    f.write(create_attribute_string(
                        attrib, "SG_", '%d ' % frame.arbitration_id.to_compound_integer() + name, val,
                        db.signal_defines[attrib].type == "STRING").encode(dbc_export_encoding, ignore_encoding_errors)
                    )

    f.write("\n".encode(dbc_export_encoding, ignore_encoding_errors))

    for env_var_name, env_var in db.env_vars.items():
        if "attributes" in env_var:
            for attribute, value in env_var["attributes"].items():
                # the loader keeps the quotes of these texts
                add_quotes = db.env_defines[attribute].type == "STRING" and not value.startswith('"')
                f.write(create_attribute_string(attribute, "EV_", env_var_name, value,
                                                add_quotes).encode(dbc_export_encoding, ignore_encoding_errors))

    # signal-values:
    for frame in db.frames:
        for signal in frame.signals:
            if signal.values:
                f.write(
                    ('VAL_ %d ' %
                     frame.arbitration_id.to_compound_integer() +
                     output_names[frame][signal]).encode(dbc_export_encoding, ignore_encoding_errors))
                for attr_name, val in sorted(signal.values.items(), key=lambda x: int(x[0])):
                    if '"' in val:
                        val = val.replace('"', '\\"')
                    f.write(
                        (' ' + str(attr_name) + ' "' + val + '"').encode(dbc_export_encoding, ignore_encoding_errors))

                f.write(";\n".encode(dbc_export_encoding, ignore_encoding_errors))

    # values of environment variables:
    for env_var_name, env_var in db.env_vars.items():
        if env_var.get("values"):
            values = "".join(' {} "{}"'.format(key, val.replace('"', '\\"')) for key, val in env_var["values"].items())
            f.write("VAL_ {}{};\n".format(env_var_name, values).encode(dbc_export_encoding, ignore_encoding_errors))

    # SIG_VALTYPE
    for frame in db.frames:
        for signal in frame.signals:
            if signal.is_float:
                if int(signal.size) > 32:
                    f.write(('SIG_VALTYPE_ %d %s : 2;\n' % (frame.arbitration_id.to_compound_integer(), output_names[frame][signal])).encode(
                        dbc_export_encoding, ignore_encoding_errors))
                else:
                    f.write(('SIG_VALTYPE_ %d %s : 1;\n' % (frame.arbitration_id.to_compound_integer(), output_names[frame][signal])).encode(
                        dbc_export_encoding, ignore_encoding_errors))

    # signal-groups:
    for frame in db.frames:
        for sigGroup in frame.signalGroups:
            f.write(("SIG_GROUP_ " + str(frame.arbitration_id.to_compound_integer()) + " " + sigGroup.name +
                     " " + str(sigGroup.id) + " :").encode(dbc_export_encoding, ignore_encoding_errors))
            for signal in sigGroup.signals:
                f.write((" " + output_names[frame][signal]).encode(dbc_export_encoding, ignore_encoding_errors))
            f.write(";\n".encode(dbc_export_encoding, ignore_encoding_errors))

    def write_multiplexer_condition(frame, signal, condition):
        parent = frame.signal_by_name(condition.parent)
        if parent is None:
            raise MultiplexValidationError(
                "Unknown parent multiplexer {} for signal {} in frame {}".format(
                    condition.parent, signal.name, frame.name))
        value_ranges = condition.value_ranges
        if not value_ranges and signal.mux_val is not None:
            value_ranges = [[signal.mux_val, signal.mux_val]]
        if not value_ranges:
            raise MultiplexValidationError(
                "Signal {} in frame {} has no values for parent {}".format(
                    signal.name, frame.name, condition.parent))
        f.write(("SG_MUL_VAL_ %d %s %s " % (
            frame.arbitration_id.to_compound_integer(),
            output_names[frame][signal],
            output_names[frame][parent])).encode(dbc_export_encoding, ignore_encoding_errors))
        f.write((", ".join(
            "%d-%d" % (minimum, maximum) for minimum, maximum in value_ranges
        )).encode(dbc_export_encoding, ignore_encoding_errors))
        f.write(";\n".encode(dbc_export_encoding, ignore_encoding_errors))

    for frame in db.frames:
        roots = [
            signal for signal in frame.signals
            if signal.is_multiplexer
            and not signal.get_multiplexer_conditions()
            and signal.mux_val is None
        ]
        for signal in frame.signals:
            if signal.multiplexer_conditions:
                conditions = signal.multiplexer_conditions
            else:
                needs_legacy_export = bool(signal.mux_val_grp) or (
                    signal.muxer_for_signal is not None and (
                        signal.is_multiplexer
                        or len(roots) != 1
                        or signal.muxer_for_signal != roots[0].name
                    )
                )
                conditions = signal.get_multiplexer_conditions() if needs_legacy_export else []
            for condition in conditions:
                write_multiplexer_condition(frame, signal, condition)


class _FollowUps(object):
    NOTHING, COMMENT, NEW_SYMBOLS = range(3)


# a keyword at the start of a line, such as "BO_ ", "BU_:" or "BA_DEF_\t"
_STATEMENT = re.compile(r"[A-Z][A-Z_]*_(?!\w)")
# a quote and a semicolon at the end of a line; after a backslash the quote can belong to the comment
_COMMENT_END = re.compile(r'(?P<backslash>\\?)" *;\Z')
# how far to search for the end of a comment after an escaped quote and a semicolon
_COMMENT_LOOKAHEAD = 100


_MatchT = typing.TypeVar("_MatchT", str, bytes)


def _match(regexp, line):
    # type: (typing.Pattern[_MatchT], typing.Any) -> typing.Match[_MatchT]
    """Match result typed as non-Optional for the load() line parser.

    Several load() branches use a match result without a None check. That is
    contained today by the per-line try/except around the loop body (its
    handler prints the line number and skips the line): a None match raises
    AttributeError at the first .group() call. Where a sibling match on the
    same line content is guarded (temp vs. temp_raw), both agree for real
    inputs. This helper only makes the existing flow explicit for mypy --
    typing.cast is the identity function, runtime behavior is unchanged.
    """
    return typing.cast(typing.Match[_MatchT], regexp.match(line))


def load(f, **options):  # type: (typing.IO, **typing.Any) -> canmatrix.CanMatrix
    dbc_import_encoding = options.get("dbcImportEncoding", 'iso-8859-1')
    dbc_comment_encoding = options.get("dbcImportCommentEncoding", dbc_import_encoding)
    float_factory = FloatFactory.get_float_factory()

    follow_up = _FollowUps.NOTHING
    comment = ""
    comment_target = None  # type: typing.Union[canmatrix.Signal, canmatrix.Frame, canmatrix.Ecu, None]
    signal = None  # type: typing.Optional[canmatrix.Signal]
    frame = None
    board_unit = None
    temp = None  # type: typing.Optional[typing.Match[str]]
    temp_raw = None  # type: typing.Optional[typing.Match[bytes]]
    tempba = None  # type: typing.Optional[typing.Match[str]]
    db = CanMatrix()
    frames_by_id = {}  # type: typing.Dict[int, canmatrix.Frame]

    def hash_arbitration_id(arbitration_id):  # type: (canmatrix.ArbitrationId) -> int
        return hash((arbitration_id.id, arbitration_id.extended))

    def get_frame_by_id(arbitration_id):  # type: (canmatrix.ArbitrationId) -> typing.Optional[canmatrix.Frame]
        try:
            return frames_by_id[hash_arbitration_id(arbitration_id)]
        except KeyError:
            return None

    def add_frame_by_id(new_frame):  # type: (canmatrix.Frame) -> None
        frames_by_id[hash_arbitration_id(new_frame.arbitration_id)] = new_frame

    lines = list(f)
    line_number = 0

    def decode_line(raw_line):  # type: (bytes) -> str
        return raw_line.decode(dbc_import_encoding, "replace").strip()

    def comment_is_complete(text):  # type: (str) -> bool
        """Check if the comment ends with this decoded and stripped line.

        An escaped quote can be part of the comment, or the comment ends with a backslash. It is only
        part of the comment if the end of the comment follows before the next statement."""
        comment_end = _COMMENT_END.search(text)
        if comment_end is None:
            return False
        if not comment_end.group("backslash"):
            return True
        for next_line in lines[line_number:line_number + _COMMENT_LOOKAHEAD]:
            next_text = decode_line(next_line)
            if _STATEMENT.match(next_text):
                return True
            if _COMMENT_END.search(next_text):
                return False
        return True

    for line_number, line in enumerate(lines, 1):
        i = line_number  # the loops below reuse i
        l = line.strip()
        if follow_up == _FollowUps.COMMENT:
            # blank lines and indentation belong to the comment
            comment_line = line.rstrip(b"\r\n")
            is_complete = comment_is_complete(decode_line(line))
            if is_complete:
                comment_line = comment_line[:comment_line.rindex(b'"')]
            try:
                comment += "\n" + comment_line.decode(dbc_comment_encoding).replace('\\"', '"')
            except (LookupError, UnicodeError):
                logger.error("Error decoding line: %d (%s)" % (i, line))
            if is_complete:
                follow_up = _FollowUps.NOTHING
                if comment_target is not None:
                    comment_target.add_comment(comment)
            continue
        if len(l) == 0:
            continue
        try:
        # if 1==1:
            decoded = l.decode(dbc_import_encoding).strip()
            if follow_up == _FollowUps.NEW_SYMBOLS:
                # the NS_ section lists bare symbol names, one per line, until
                # the next section keyword (usually BS_:) starts.
                if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", decoded):
                    db.new_symbols.append(decoded)
                    continue
                follow_up = _FollowUps.NOTHING
            if decoded.startswith("NS_ ") or decoded == "NS_:":
                follow_up = _FollowUps.NEW_SYMBOLS
                continue
            if decoded.startswith("BO_ "):
                # the SG_ lines of a frame that fails to load must not end up
                # in the frame before it
                frame = None
                regexp = re.compile(r"^BO_ ([^\ ]+) ([^\ ]+) *: *([^\ :]+) ([^\ ]+)")
                temp = _match(regexp, decoded)
    #            db.frames.addFrame(Frame(temp.group(1), temp.group(2), temp.group(3), temp.group(4)))
                frame = Frame(temp.group(2), arbitration_id=int(temp.group(1)),
                                        size=int(temp.group(3)), transmitters=temp.group(4).split())
                db.frames.append(frame)
                add_frame_by_id(frame)
            elif decoded.startswith("SG_ "):
                # frame comes from the preceding BO_ line; on malformed input (SG_ without a
                # preceding BO_) it is None and the dereference is contained by the per-line
                # handler at the end of the loop -- the cast only makes this flow explicit
                # for mypy, runtime behavior is unchanged
                frame = typing.cast(Frame, frame)
                original_line = l
                if decoded.strip().endswith(r'"'):
                    decoded += r" Vector__XXX"
                    original_line += b" Vector__XXX"
                pattern = r"^SG_ +(\S+) *: *(\d+)\|(\d+)@(\d+)([\+|\-]) *\(([0-9.+\-eE]+), *([0-9.+\-eE]+)\) *\[([0-9.+\-eE]+)\|([0-9.+\-eE]+)\] +\"(.*)\" +(.*)"
                regexp = re.compile(pattern)
                temp = regexp.match(decoded)
                regexp_raw = re.compile(pattern.encode(dbc_import_encoding))
                temp_raw = _match(regexp_raw, original_line)
                if temp:
                    receiver = [b.strip() for b in temp.group(11).split(',')]

                    extras = {}  # type: typing.Dict[typing.Any, typing.Any]
#                    if float_factory is not None:
#                        extras['float_factory'] = float_factory

                    temp_signal = Signal(
                        temp.group(1),
                        start_bit=int(temp.group(2)),
                        size=int(temp.group(3)),
                        is_little_endian=(int(temp.group(4)) == 1),
                        is_signed=(temp.group(5) == '-'),
                        factor=temp.group(6),
                        offset=temp.group(7),
                        min=temp.group(8),
                        max=temp.group(9),
                        unit=unescape_quotes(temp_raw.group(10).decode(dbc_import_encoding)),
                        receivers=receiver,
                        **extras
                    )
                    if not temp_signal.is_little_endian:
                        # startbit of motorola coded signals are MSB in dbc
                        temp_signal.set_startbit(int(temp.group(2)), bitNumbering=1)
                    _map_zero_bounds_to_none(temp_signal)
                    frame.add_signal(temp_signal)
    #                db.frames.addSignalToLastFrame(tempSig)
                else:
                    pattern = r"^SG_ +(\S+) +(\S+) *: *(\d+)\|(\d+)@(\d+)([\+|\-]) *\(([0-9.+\-eE]+),([0-9.+\-eE]+)\) *\[([0-9.+\-eE]+)\|([0-9.+\-eE]+)\] +\"(.*)\" +(.*)"
                    regexp = re.compile(pattern)
                    regexp_raw = re.compile(pattern.encode(dbc_import_encoding))
                    temp = _match(regexp, decoded)
                    temp_raw = _match(regexp_raw, original_line)
                    receiver = [b.strip() for b in temp.group(12).split(',')]
                    multiplex = temp.group(2)  # type: str

                    is_complex_multiplexed = False
                    is_multiplexer = False

                    if multiplex == 'M':
                        multiplex = 'Multiplexor'
                        is_multiplexer = True
                    elif multiplex.endswith('M'):
                        is_complex_multiplexed = True
                        multiplex = multiplex[:-1]

                    # the mux token stays a str above; the Signal kwarg accepts str or int
                    multiplex_value = multiplex  # type: typing.Union[str, int]
                    if multiplex != 'Multiplexor':
                        try:
                            multiplex_value = int(multiplex[1:])
                        except:
                            raise Exception('error decoding line', line)

                    extras = {}
#                    if float_factory is not None:
#                        extras['float_factory'] = float_factory

                    temp_signal = Signal(
                        temp.group(1),
                        start_bit=int(temp.group(3)),
                        size=int(temp.group(4)),
                        is_little_endian=(int(temp.group(5)) == 1),
                        is_signed=(temp.group(6) == '-'),
                        factor=temp.group(7),
                        offset=temp.group(8),
                        min=temp.group(9),
                        max=temp.group(10),
                        unit=unescape_quotes(temp_raw.group(11).decode(dbc_import_encoding)),
                        receivers=receiver,
                        multiplex=multiplex_value,
                        **extras
                    )

                    if is_complex_multiplexed or is_multiplexer:
                        temp_signal.is_multiplexer = True
                        temp_signal.multiplex = 'Multiplexor'

                    if not temp_signal.is_little_endian:
                        # startbit of motorola coded signals are MSB in dbc
                        temp_signal.set_startbit(int(temp.group(3)), bitNumbering=1)
                    _map_zero_bounds_to_none(temp_signal)
                    frame.add_signal(temp_signal)

                    if is_complex_multiplexed:
                        frame.is_complex_multiplexed = True

            elif decoded.startswith("BO_TX_BU_ "):
                regexp = re.compile(r"^BO_TX_BU_ ([0-9]+) *: *([^ ].*);")
                temp = _match(regexp, decoded)
                # unknown frame id -- the None dereference below is contained by the per-line handler
                frame = typing.cast(Frame, get_frame_by_id(ArbitrationId.from_compound_integer(int(temp.group(1)))))
                for ecu_name in temp.group(2).split(','):
                    frame.add_transmitter(ecu_name)
            elif decoded.startswith("CM_ SG_ "):
                pattern = r"^CM_ +SG_ +(\S+) +(\S+) +\"(.*)\" *;"
                regexp = re.compile(pattern)
                regexp_raw = re.compile(pattern.encode(dbc_import_encoding))
                temp = regexp.match(decoded)
                temp_raw = _match(regexp_raw, l)
                if temp and comment_is_complete(temp.group(0)):
                    # unknown frame id -- the None dereference below is contained by the per-line handler
                    frame = typing.cast(Frame, get_frame_by_id(ArbitrationId.from_compound_integer(int(temp.group(1)))))
                    signal = frame.signal_by_name(temp.group(2))
                    if signal:
                        try:
                            signal.add_comment(temp_raw.group(3).decode(
                                dbc_comment_encoding).replace('\\"', '"'))
                        except:
                            logger.error(
                                "Error decoding line: %d (%s)" %
                                (i, line))
                else:
                    pattern = r"^CM_ +SG_ +(\S+) +(\S+) +\"(.*)"
                    regexp = re.compile(pattern)
                    regexp_raw = re.compile(pattern.encode(dbc_import_encoding))
                    temp = regexp.match(decoded)
                    temp_raw = _match(regexp_raw, line.lstrip().rstrip(b"\r\n"))
                    if temp:
                        # unknown frame id -- the None dereference below is contained by the per-line handler
                        frame = typing.cast(Frame, get_frame_by_id(ArbitrationId.from_compound_integer(int(temp.group(1)))))
                        signal = frame.signal_by_name(temp.group(2))
                        try:
                            comment = temp_raw.group(3).decode(
                                dbc_comment_encoding).replace('\\"', '"')
                        except:
                            logger.error(
                                "Error decoding line: %d (%s)" %
                                (i, line))
                        comment_target = signal
                        follow_up = _FollowUps.COMMENT

            elif decoded.startswith("CM_ BO_ "):
                pattern = r"^CM_ +BO_ +(\S+) +\"(.*)\" *;"
                regexp = re.compile(pattern)
                regexp_raw = re.compile(pattern.encode(dbc_import_encoding))
                temp = regexp.match(decoded)
                temp_raw = _match(regexp_raw, l)
                if temp and comment_is_complete(temp.group(0)):
                    frame = get_frame_by_id(ArbitrationId.from_compound_integer(int(temp.group(1))))
                    if frame:
                        try:
                            frame.add_comment(temp_raw.group(2).decode(
                                dbc_comment_encoding).replace('\\"', '"'))
                        except:
                            logger.error(
                                "Error decoding line: %d (%s)" %
                                (i, line))
                else:
                    pattern = r"^CM_ +BO_ +(\S+) +\"(.*)"
                    regexp = re.compile(pattern)
                    regexp_raw = re.compile(pattern.encode(dbc_import_encoding))
                    temp = regexp.match(decoded)
                    temp_raw = _match(regexp_raw, line.lstrip().rstrip(b"\r\n"))
                    if temp:
                        frame = get_frame_by_id(ArbitrationId.from_compound_integer(int(temp.group(1))))
                        try:
                            comment = temp_raw.group(2).decode(
                                dbc_comment_encoding).replace('\\"', '"')
                        except:
                            logger.error(
                                "Error decoding line: %d (%s)" %
                                (i, line))
                        comment_target = frame
                        follow_up = _FollowUps.COMMENT
            elif decoded.startswith("CM_ BU_ "):
                pattern = r"^CM_ +BU_ +(\S+) +\"(.*)\" *;"
                regexp = re.compile(pattern)
                regexp_raw = re.compile(pattern.encode(dbc_import_encoding))
                temp = regexp.match(decoded)
                temp_raw = _match(regexp_raw, l)
                if temp and comment_is_complete(temp.group(0)):
                    board_unit = db.ecu_by_name(temp.group(1))
                    if board_unit:
                        try:
                            board_unit.add_comment(temp_raw.group(2).decode(
                                dbc_comment_encoding).replace('\\"', '"'))
                        except:
                            logger.error("Error decoding line: %d (%s)" % (i, line))
                else:
                    pattern = r"^CM_ +BU_ +(\S+) +\"(.*)"
                    regexp = re.compile(pattern)
                    regexp_raw = re.compile(pattern.encode(dbc_import_encoding))
                    temp = regexp.match(decoded)
                    temp_raw = _match(regexp_raw, line.lstrip().rstrip(b"\r\n"))
                    if temp:
                        board_unit = db.ecu_by_name(temp.group(1))
                        if board_unit:
                            try:
                                comment = temp_raw.group(2).decode(
                                    dbc_comment_encoding).replace('\\"', '"')
                            except:
                                logger.error(
                                    "Error decoding line: %d (%s)" %
                                    (i, line))
                            comment_target = board_unit
                            follow_up = _FollowUps.COMMENT
            elif decoded.startswith("BU_:"):
                pattern = r"^BU_\:(.*)"
                regexp = re.compile(pattern)
                regexp_raw = re.compile(pattern.encode(dbc_import_encoding))
                temp = regexp.match(decoded)
                if temp:
                    my_temp_list = temp.group(1).split(' ')
                    for ele in my_temp_list:
                        if ele.strip():
                            db.ecus.append(Ecu(ele))

            elif decoded.startswith("VAL_ "):
                regexp = re.compile(r"^VAL_ +(?:(\d+) +)?(\S+) +((?:[^ ].*)?);")
                temp = regexp.match(decoded)
                if temp:
                    frame_id = temp.group(1)
                    signal_name = temp.group(2)
                    temp_list = list(canmatrix.utils.escape_aware_split(temp.group(3), '"'))

                    if frame_id:  # value for Frame
                        try:
                            # unknown frame id -- the None dereference below is contained by the per-line handler
                            frame = typing.cast(Frame, get_frame_by_id(ArbitrationId.from_compound_integer(int(frame_id))))
                            sg = frame.signal_by_name(signal_name)
                            for i in range(math.floor(len(temp_list) / 2)):
                                val = temp_list[i * 2 + 1]
                                val = val.replace('\\"', '"')
                                if sg:
                                    sg.add_values(temp_list[i * 2], val)
                        except:
                            logger.error("Error with Line: " + str(temp_list))
                    else:                        
                        try:
                            values = db.env_vars[signal_name]['values']
                            for i in range(math.floor(len(temp_list) / 2)):
                                val = temp_list[i * 2 + 1]
                                val = val.replace('\\"', '"')
                                values[temp_list[i * 2].strip()]=val
                        except:
                            logger.error("Error with Line: " + str(temp_list))

            elif decoded.startswith("VAL_TABLE_ "):
                regexp = re.compile(r"^VAL_TABLE_ +(\S+) +((?:[^ ].*)?);")
                temp = regexp.match(decoded)
                if temp:
                    table_name = temp.group(1)
                    temp_list = list(canmatrix.utils.escape_aware_split(temp.group(2), '"'))
                    value_hash = {}
                    try:
                        for i in range(math.floor(len(temp_list) / 2)):
                            val = temp_list[i * 2 + 1].replace('\\"', '"')
                            value_hash[temp_list[i * 2].strip()] = val.strip()
                    except:
                        logger.error("Error with Line: " + str(temp_list))
                    db.add_value_table(table_name, value_hash)
                else:
                    logger.debug(l)

            elif decoded.startswith("BA_DEF_") and decoded[7:].strip()[:3] in ["SG_", "BO_", "BU_", "EV_"]:
                substring = decoded[7:].strip()
                define_type = substring[:3]
                substring = substring[3:].strip()
                pattern = r"^\"([^\"]+)\" +([^ ].*);"
                regexp = re.compile(pattern)
                regexp_raw = re.compile(pattern.encode(dbc_import_encoding))
                temp = regexp.match(substring)
                substring_line = l[7:].strip()[3:].strip()
                temp_raw = _match(regexp_raw, substring_line)
                if temp:
                    if define_type == "SG_":
                        db.add_signal_defines(temp.group(1), temp_raw.group(2).decode(dbc_import_encoding))
                    elif define_type == "BO_":
                        db.add_frame_defines(temp.group(1), temp_raw.group(2).decode(dbc_import_encoding))
                    elif define_type == "BU_":
                        db.add_ecu_defines(temp.group(1), temp_raw.group(2).decode(dbc_import_encoding))
                    elif define_type == "EV_":
                        db.add_env_defines(temp.group(1), temp_raw.group(2).decode(dbc_import_encoding))

            elif decoded.startswith("BA_DEF_ "):
                pattern = r"^BA_DEF_ +\"([^\"]+)\" +([^ ].*);"
                regexp = re.compile(pattern)
                regexp_raw = re.compile(pattern.encode(dbc_import_encoding))
                temp = regexp.match(decoded)
                temp_raw = _match(regexp_raw, l)
                if temp:
                    db.add_global_defines(temp.group(1),
                                          temp_raw.group(2).decode(dbc_import_encoding))

            elif decoded.startswith("BA_ "):
                regexp = re.compile(r"^BA_ +\".+?\" +(.+)")
                tempba = _match(regexp, decoded)

                if tempba.group(1).strip().startswith("BO_ "):
                    regexp = re.compile(r"^BA_ +\"([^\"]+)\" +BO_ +(\d+) +([^ ].*);")
                    temp = _match(regexp, decoded)
                    # unknown frame id -- the None dereference is contained by the per-line handler
                    frame = typing.cast(Frame, get_frame_by_id(ArbitrationId.from_compound_integer(int(temp.group(2)))))
                    frame.add_attribute(temp.group(1), temp.group(3))
                elif tempba.group(1).strip().startswith("SG_ "):
                    regexp = re.compile(r"^BA_ +\"([^\"]+)\" +SG_ +(\d+) +(\S+) +([^ ].*);")
                    temp = regexp.match(decoded)
                    if temp is not None:
                        # unknown frame/signal -- the None dereference is contained by the per-line handler
                        frame = typing.cast(Frame, get_frame_by_id(ArbitrationId.from_compound_integer(int(temp.group(2)))))
                        signal = typing.cast(Signal, frame.signal_by_name(temp.group(3)))
                        signal.add_attribute(temp.group(1), temp.group(4))
                elif tempba.group(1).strip().startswith("EV_ "):
                    regexp = re.compile(r"^BA_ +\"([^\"]+)\" +EV_ +(\S+) +((?:[^ ].*)?);")
                    temp = regexp.match(decoded)
                    if temp is not None:
                        db.add_env_attribute(temp.group(2), temp.group(1), temp.group(3))
                elif tempba.group(1).strip().startswith("BU_ "):
                    regexp = re.compile(r"^BA_ +\"([^\"]*)\" +BU_ +(\S+) +([^ ].*);")
                    temp = _match(regexp, decoded)
                    ecu = db.ecu_by_name(temp.group(2))
                    if ecu is None:
                        ecu = Ecu(temp.group(2))
                        db.add_ecu(ecu)
                    ecu.add_attribute(
                        temp.group(1),
                        temp.group(3))
                elif '"BusType"' in decoded:
                    regexp = re.compile(r"^BA_ +\"BusType\" +\"(.+?)\" *; *")
                    temp = regexp.match(decoded)
                    if temp:
                        db.add_attribute("BusType", f'"{temp.group(1)}"')
                elif '"Baudrate"' in decoded:
                    regexp = re.compile(r"^BA_ +\"Baudrate\" +([^ ;](?:[^;]*[^ ;])?) *;")
                    temp = regexp.match(decoded)
                    if temp:
                        db.add_attribute("Baudrate", f'{temp.group(1)}')
                else:
                    regexp = re.compile(r"^BA_ +\"([^\"]+)\" +([^ ].*);")
                    temp = regexp.match(decoded)
                    if temp:
                        db.add_attribute(temp.group(1), temp.group(2))

            elif decoded.startswith("SIG_GROUP_ "):
                regexp = re.compile(r"^SIG_GROUP_ +(\S+) +(\S+) +(\S+) +\:(.*);")
                temp = _match(regexp, decoded)
                frame = get_frame_by_id(ArbitrationId.from_compound_integer(int(temp.group(1))))
                if frame is not None:
                    signal_array = temp.group(4).split(' ')
                    # group id as int, matching the Frame.add_signal_group annotation and all
                    # other importers (owner decision, #1119 round 5.5); a non-numeric id fails
                    # the line with ValueError, contained by the per-line handler like other
                    # malformed lines
                    frame.add_signal_group(temp.group(2), int(temp.group(3)), signal_array)

            elif decoded.startswith("SIG_VALTYPE_ "):
                regexp = re.compile(r"^SIG_VALTYPE_ +(\S+) +([^\s:]+)\s*\:(.*);")
                temp = _match(regexp, decoded)
                frame = get_frame_by_id(ArbitrationId.from_compound_integer(int(temp.group(1))))
                if frame:
                    # unknown signal name -- the None dereference below is contained by the per-line handler
                    signal = typing.cast(Signal, frame.signal_by_name(temp.group(2)))
                    signal.is_float = True
    #                SIG_VALTYPE_ 0 float : 1;

            elif decoded.startswith("BA_DEF_DEF_ "):
                pattern = r"^BA_DEF_DEF_ +\"([^\"]+)\" +([^ ;](?:[^;]*[^ ;])?) *;"
                regexp = re.compile(pattern)
                regexp_raw = re.compile(pattern.encode(dbc_import_encoding))
                temp = regexp.match(decoded)
                temp_raw = _match(regexp_raw, l)
                if temp:
                    db.add_define_default(temp.group(1),
                                          unescape_quotes(temp_raw.group(2).decode(dbc_import_encoding)))
            elif decoded.startswith("SG_MUL_VAL_ "):
                pattern = r"^SG_MUL_VAL_ +([0-9]+) +([\S\-]+) +([\S\-]+) +((?:[^ ].*)?);"
                regexp = re.compile(pattern)
                temp = regexp.match(decoded)
                if not temp:
                    continue
                frame_id = temp.group(1)
                signal_name = temp.group(2)
                muxer_for_signal = temp.group(3)
                frame = get_frame_by_id(ArbitrationId.from_compound_integer(int(frame_id)))
                if frame is None:
                    raise ParseError("SG_MUL_VAL_ references unknown frame {} at line {}".format(frame_id, i))
                signal = frame.signal_by_name(signal_name)
                if signal is None:
                    raise ParseError(
                        "SG_MUL_VAL_ references unknown signal {} in frame {} at line {}".format(
                            signal_name, frame_id, i))
                parent = frame.signal_by_name(muxer_for_signal)
                if parent is None or not parent.is_multiplexer:
                    raise ParseError(
                        "SG_MUL_VAL_ references unknown multiplexer {} at line {}".format(
                            muxer_for_signal, i))
                value_ranges = []
                for value_range in temp.group(4).split(','):
                    range_match = re.fullmatch(
                        r"\s*([+-]?\d+)\s*-\s*([+-]?\d+)\s*", value_range)
                    if not range_match:
                        raise ParseError(
                            "Invalid multiplexer range {!r} at line {}".format(value_range, i))
                    value_ranges.append([int(range_match.group(1)), int(range_match.group(2))])
                try:
                    signal.add_multiplexer_condition(muxer_for_signal, value_ranges)
                except ValueError as exc:
                    raise ParseError("Invalid SG_MUL_VAL_ at line {}: {}".format(i, exc))
                frame.is_complex_multiplexed = True
            elif decoded.startswith("EV_ "):
                pattern = r"^EV_ +([\S\-\_]+?) *\: +([0-9]+) +\[([0-9.+\-eE]+)\|([0-9.+\-eE]+)\] +\"([^\"]*)\" +([0-9.+\-eE]+) +([0-9.+\-eE]+) +([\S\-]+?) +((?:[^ ].*)?);"
                regexp = re.compile(pattern)
                temp = _match(regexp, decoded)

                var_name = temp.group(1)
                var_type = temp.group(2)
                min_value = temp.group(3)
                max_value = temp.group(4)
                unit = temp.group(5)
                initial_value = temp.group(6)
                ev_id = temp.group(7)
                access_type = temp.group(8)
                access_nodes = temp.group(9).split(",")
                db.add_env_var(var_name, {"varType": var_type, "min": min_value, "max": max_value, "unit": unit,
                                          "initialValue": initial_value, "evId": ev_id, "accessType": access_type,
                                          "accessNodes": access_nodes, "values": {}})

        # else:
        except Exception as exc:
            if isinstance(exc, ParseError):
                raise
            print("error with line no: %d" % i)
            print(line)
# Backtracking
    env_var_names = list(db.env_vars.keys())
    for env_var_name in env_var_names:
        env_var = db.env_vars[env_var_name]
        if 'SystemEnvVarLongSymbol' in env_var.get("attributes", ""):
            long_name = env_var["attributes"]["SystemEnvVarLongSymbol"][1:-1]
            del(env_var["attributes"]["SystemEnvVarLongSymbol"])
            db.env_vars[long_name] = db.env_vars.pop(env_var_name)
    long_ecu_names = {}  # type: typing.Dict[str, str]
    for ecu in db.ecus:
        long_symbol = ecu.attributes.get("SystemNodeLongSymbol", None)
        if long_symbol is not None:
            long_name = long_symbol[1:-1]
            long_ecu_names[ecu.name] = long_name
            ecu.name = long_name
            ecu.del_attribute("SystemNodeLongSymbol")
    replace_ecu_names(db, long_ecu_names)
    for frame in db.frames:
        long_symbol = frame.attributes.get("SystemMessageLongSymbol", None)
        if long_symbol is not None:
            frame.name = long_symbol[1:-1]
            frame.del_attribute("SystemMessageLongSymbol")
        # receiver is only given in the signals, so do propagate the receiver
        # to the frame:
        frame.update_receiver()
        # extended-flag is implicit in can id, thus repair this:
        # if frame.id > 0x80000000:
        #     frame.id -= 0x80000000
        #     frame.extended = 1

        renamed_signals = {}
        for signal in frame.signals:
            start_value = signal.attribute("GenSigStartValue", db=db)
            try:
                # STRING attributes are still in quotes here
                gen_sig_start_value = float_factory(str(start_value).strip('"'))
            except (ArithmeticError, ValueError):
                # the attribute can be missing, empty or no number
                gen_sig_start_value = float_factory(signal.phys2raw(None))
            signal.initial_value = (gen_sig_start_value * signal.factor) + signal.offset
            if signal.attribute("SystemSignalLongSymbol") is not None:
                old_name = signal.name
                signal.short_name = signal.name
                signal.name = signal.attribute("SystemSignalLongSymbol")[1:-1]
                signal.del_attribute("SystemSignalLongSymbol")
                renamed_signals[old_name] = signal.name
        for signal in frame.signals:
            if signal.muxer_for_signal in renamed_signals:
                signal.muxer_for_signal = renamed_signals[signal.muxer_for_signal]
            for condition in signal.multiplexer_conditions:
                if condition.parent in renamed_signals:
                    condition.parent = renamed_signals[condition.parent]
    for define in db.global_defines:
        if db.global_defines[define].type == "STRING":
            if define in db.attributes:
                db.attributes[define] = unescape_quotes(db.attributes[define][1:-1])
    for define in db.ecu_defines:
        if db.ecu_defines[define].type == "STRING":
            for ecu in db.ecus:
                if define in ecu.attributes:
                    ecu.attributes[define] = unescape_quotes(ecu.attributes[define][1:-1])
    for define in db.frame_defines:
        if db.frame_defines[define].type == "STRING":
            for frame in db.frames:
                if define in frame.attributes:
                    frame.attributes[define] = unescape_quotes(frame.attributes[define][1:-1])
    for define in db.signal_defines:
        if db.signal_defines[define].type == "STRING":
            for frame in db.frames:
                for signal in frame.signals:
                    if define in signal.attributes:
                        signal.attributes[define] = unescape_quotes(signal.attributes[define][1:-1])
    # read the cycle times after the quotes of STRING attributes are removed
    for frame in db.frames:
        frame.cycle_time = canmatrix.utils.decode_cycle_time(frame.attribute("GenMsgCycleTime", db=db))
        for signal in frame.signals:
            # no define default for signals: a GenSigCycleTime default would give signals
            # a cycle time the file never specified and change effective_cycle_time
            # (gcd over all cycle times) of frames that are correct today (#1087)
            signal.cycle_time = canmatrix.utils.decode_cycle_time(signal.attributes.get("GenSigCycleTime", 0))

    db.enum_attribs_to_values()
    frame_format_define = db.frame_defines.get("VFrameFormat")
    if frame_format_define is not None and frame_format_define.type in ("INT", "HEX"):
        if any(_get_frame_format(frame, db) for frame in db.frames):
            logger.warning(
                "VFrameFormat is defined as %s, not as ENUM. Interpreting the numbers in the standard ENUM order (%s)",
                frame_format_define.type,
                ", ".join("{}={}".format(number, name) for number, name in FRAME_FORMATS.items()))
    for frame in db.frames:
        frame.multiplex_signals()
        roots = [
            signal for signal in frame.signals
            if signal.is_multiplexer
            and not signal.get_multiplexer_conditions()
            and signal.mux_val is None
        ]
        has_explicit_conditions = any(
            signal.multiplexer_conditions for signal in frame.signals)
        if has_explicit_conditions or (roots and (frame.is_complex_multiplexed or len(roots) > 1)):
            try:
                frame.validate_multiplexing()
            except MultiplexValidationError as exc:
                raise ParseError("Invalid multiplexing in frame {}: {}".format(frame.name, exc))
        frame_format = _get_frame_format(frame, db)
        if "_FD" in frame_format:
            frame.is_fd = True
        # the identifiers of J1939 are always extended
        if "J1939PG" in frame_format and frame.arbitration_id.extended:
            frame.is_j1939 = True
    db.update_ecu_list()
    db.del_ecu("Vector__XXX")

#    db.del_frame_attributes(["GenMsgCycleTime"])
#    db.del_signal_attributes(["GenSigCycleTime"])
#    db.del_signal_attributes(["GenSigStartValue"])
#    if "GenMsgCycleTime" in db.frame_defines:
#        del (db.frame_defines["GenMsgCycleTime"])
#    if "GenSigCycleTime" in db.signal_defines:
#        del (db.signal_defines["GenSigCycleTime"])
#    if "GenSigStartValue" in db.signal_defines:
#        del (db.signal_defines["GenSigStartValue"])

    free_signals_dummy_frame = db.frame_by_name("VECTOR__INDEPENDENT_SIG_MSG")
    if free_signals_dummy_frame is not None and free_signals_dummy_frame.arbitration_id.id == 0x40000000:
        db.signals = free_signals_dummy_frame.signals
        db.remove_frame(free_signals_dummy_frame)

    return db
