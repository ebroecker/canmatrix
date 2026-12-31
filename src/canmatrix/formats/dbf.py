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
# this script imports dbf-files in a canmatrix-object
# dbf-files are the can-matrix-definitions of the busmaster-project (http://rbei-etas.github.io/busmaster/)
#

import copy
import decimal
import logging
import math
import re
import typing
from builtins import *

import canmatrix.utils
import canmatrix.formats.xls_common
from canmatrix.Frame import Frame
from canmatrix.Signal import Signal
from canmatrix._canmatrix import CanMatrix
from canmatrix.Ecu import Ecu
from canmatrix.ArbitrationId import ArbitrationId
from canmatrix.Define import Define
from canmatrix.FloatFactory import FloatFactory

logger = logging.getLogger(__name__)


# TODO support for [START_PARAM_NODE_RX_SIG]
# TODO support for [START_PARAM_NODE_TX_MSG]


def decode_define(line):  # type: (str) -> typing.Tuple[str, str, str]
    (define, value_type, value) = line.split(',', 2)
    value_type = value_type.strip()
    if value_type in ("INT", "HEX", "FLOAT"):
        # BUSMASTER writes the default before min and max
        (default, Min, Max) = value.split(',', 2)
        my_def = value_type + ' ' + Min.strip() + ' ' + Max.strip()
        default = default.strip()
    elif value_type == "ENUM":
        enums = re.findall(r'"[^"]*"', value)
        if value.endswith('"'):
            # BUSMASTER writes the default before the values
            default = enums.pop(0)
        else:
            # canmatrix <= 1.3.2 wrote the default last and without quotes
            default = value.rsplit(',', 1)[1]
        my_def = value_type + "  " + ','.join(enums)
    elif value_type == "STRING":
        my_def = value_type
        default = value
    else:
        logger.debug(line)

    return define[1:-1], my_def, default


def encode_define(name, define):  # type: (str, Define) -> str
    default_val = define.defaultValue
    if default_val is None:
        default_val = "0"
    if define.type in ("INT", "HEX", "FLOAT"):
        (min_val, max_val) = define.definition.split()[1:3]
        return '"%s",%s,%s,%s,%s\n' % (name, define.type, default_val, min_val, max_val)
    if define.type == "ENUM":
        values = ','.join('"%s"' % value for value in define.values)
        return '"%s",ENUM,"%s",%s\n' % (name, define.defaultValue or "", values)
    if define.type != "STRING":
        logger.warning("dbf export of attribute type %s not supported; replaced by STRING", define.definition)
    return '"%s",STRING,%s\n' % (name, define.defaultValue or "")


def decode_comment(text):  # type: (str) -> str
    # remove only the surrounding quotes and the semicolon, the comment can end with these characters too
    match = re.match(r'\s*"(.*)"\s*;?$', text)
    return match.group(1) if match else text.strip('";')


def _arbitration_id(frame_id, frame_format):  # type: (str, typing.Optional[str]) -> ArbitrationId
    # dbf writes the plain id and marks extended frames with frame format 'X'
    compound_id = int(frame_id)
    if frame_format is not None and frame_format.strip() == 'X':
        compound_id |= ArbitrationId.compound_extended_mask
    return ArbitrationId.from_compound_integer(compound_id)


def _frame_format(frame):  # type: (Frame) -> str
    return 'X' if frame.arbitration_id.extended else 'S'


def set_initial_value(signal, start_value):
    # type: (Signal, typing.Any) -> None
    try:
        signal.initial_value = signal.float_factory(start_value) * signal.factor + signal.offset
    except (ArithmeticError, TypeError, ValueError):
        # the attribute can be missing, empty or no number
        pass


def _format_number(number, rel_tol=0):  # type: (float, float) -> str
    # shortest spelling that reads back as number (within rel_tol), e.g. 4294967295 and not 4.29497e+09;
    # '{:.17g}' always round-trips a float
    for fmt in ('{:g}', '{:.15g}'):
        text = fmt.format(number)
        if math.isclose(float(text), number, rel_tol=rel_tol, abs_tol=0):
            return text
    return '{:.17g}'.format(number)



def load(f, **options):  # type: (typing.IO, **typing.Any) -> canmatrix.CanMatrix
    dbf_import_encoding = options.get("dbfImportEncoding", 'iso-8859-1')
    float_factory = FloatFactory.get_float_factory()
    is_j1939 = False
    db = CanMatrix()

    mode = ''
    for line in f:
        line = line.decode(dbf_import_encoding).strip()

        if mode == 'SignalDescription':
            if line.startswith(
                    "[END_DESC_SIG]") or line.startswith("[END_DESC]"):
                mode = ''
            else:
                # the name can contain spaces, the comment starts with a quote
                match = re.match(r'(\S+) (\S+) ([^"]+) (.*)', line)
                if match is None:
                    logger.warning("dbf import: skipping malformed SignalDescription line %r", line)
                    continue
                (bo_id, tem_s, signal_name, comment) = match.groups()
                comment = decode_comment(comment)
                frame = db.frame_by_id(_arbitration_id(bo_id, tem_s))
                if frame is None:
                    logger.warning("dbf import: SignalDescription for unknown frame %s %s, skipping", bo_id, tem_s)
                    continue
                signal = frame.signal_by_name(signal_name)
                if signal is None:
                    logger.warning("dbf import: SignalDescription for unknown signal %r in frame %s %s, skipping",
                                   signal_name, bo_id, tem_s)
                    continue
                signal.add_comment(comment)

        if mode == 'BUDescription':
            if line.startswith(
                    "[END_DESC_NODE]") or line.startswith("[END_DESC]"):
                mode = ''
            else:
                (bu_name, comment) = line.split(' ', 1)
                comment = decode_comment(comment)
                ecu = db.ecu_by_name(bu_name)
                if ecu is None:
                    logger.warning("dbf import: BUDescription for unknown ECU %r, skipping", bu_name)
                    continue
                ecu.add_comment(comment)

        if mode == 'FrameDescription':
            if line.startswith(
                    "[END_DESC_MSG]") or line.startswith("[END_DESC]"):
                mode = ''
            else:
                (bo_id, tem_s, comment) = line.split(' ', 2)
                comment = decode_comment(comment)
                frame = db.frame_by_id(_arbitration_id(bo_id, tem_s))
                if frame:
                    frame.add_comment(comment)

        elif mode == 'ParamMsgVal':
            if line.startswith("[END_PARAM_MSG_VAL]"):
                mode = ''
            else:
                (bo_id, tem_s, attrib, value) = line.split(',', 3)
                frame = db.frame_by_id(_arbitration_id(bo_id, tem_s))
                if frame is None:
                    logger.warning("dbf import: ParamMsgVal for unknown frame %s %s, skipping", bo_id, tem_s)
                    continue
                frame.add_attribute(attrib.replace('"', ''), value.replace('"', ''))

        elif mode == 'ParamNodeVal':
            if line.startswith("[END_PARAM_NODE_VAL]"):
                mode = ''
            else:
                (bu, attrib, value) = line.split(',', 2)
                ecu = db.ecu_by_name(bu)
                if ecu is None:
                    logger.warning("dbf import: ParamNodeVal for unknown ECU %r, skipping", bu)
                    continue
                ecu.add_attribute(attrib.replace('"', ''), value.strip('"'))

        elif mode == 'ParamNetVal':
            if line.startswith("[END_PARAM_NET_VAL]"):
                mode = ''
            else:
                (attrib, value) = line.split(',', 1)
                db.add_attribute(attrib.replace('"', ''), value.strip('"'))

        elif mode == 'ParamSigVal':
            if line.startswith("[END_PARAM_SIG_VAL]"):
                mode = ''
            else:
                (bo_id, tem_s, signal_name, attrib, value) = line.split(',', 4)
                frame = db.frame_by_id(_arbitration_id(bo_id, tem_s))
                if frame is None:
                    logger.warning("dbf import: ParamSigVal for unknown frame %s %s, skipping", bo_id, tem_s)
                    continue
                signal = frame.signal_by_name(signal_name)
                if signal is None:
                    logger.warning("dbf import: ParamSigVal for unknown signal %r in frame %s %s, skipping",
                                   signal_name, bo_id, tem_s)
                    continue
                signal.add_attribute(attrib.replace('"', ''), value.strip('"'))

        elif mode == 'ParamSig':
            if line.startswith("[END_PARAM_SIG]"):
                mode = ''
            else:
                (name, define, default) = decode_define(line)
                db.add_signal_defines(name, define)
                db.add_define_default(name, default)

        elif mode == 'ParamMsg':
            if line.startswith("[END_PARAM_MSG]"):
                mode = ''
            else:
                (name, define, default) = decode_define(line)
                db.add_frame_defines(name, define)
                db.add_define_default(name, default)

        elif mode == 'ParamNode':
            if line.startswith("[END_PARAM_NODE]"):
                mode = ''
            else:
                (name, define, default) = decode_define(line)
                db.add_ecu_defines(name, define)
                db.add_define_default(name, default)

        elif mode == 'ParamNet':
            if line.startswith("[END_PARAM_NET]"):
                mode = ''
            else:
                (name, define, default) = decode_define(line)
                db.add_global_defines(name, define)
                db.add_define_default(name, default)

        else:
            if line.startswith("[PROTOCOL]") and "J1939" in line:
                is_j1939 = True
            if line.startswith("[START_DESC_SIG]"):
                mode = 'SignalDescription'

            if line.startswith("[START_DESC_MSG]"):
                mode = 'FrameDescription'

            if line.startswith("[START_DESC_NODE]"):
                mode = 'BUDescription'

            if line.startswith("[START_PARAM_NODE_VAL]"):
                mode = 'ParamNodeVal'

            if line.startswith("[START_PARAM_NET_VAL]"):
                mode = 'ParamNetVal'

            if line.startswith("[START_PARAM_MSG_VAL]"):
                mode = 'ParamMsgVal'

            if line.startswith("[START_PARAM_SIG_VAL]"):
                mode = 'ParamSigVal'

            if line.startswith("[START_PARAM_SIG]"):
                mode = 'ParamSig'
            if line.startswith("[START_PARAM_MSG]"):
                mode = 'ParamMsg'
            if line.startswith("[START_PARAM_NODE]"):
                mode = 'ParamNode'
            if line.startswith("[START_PARAM_NET]"):
                mode = 'ParamNet'

            if line.startswith("[START_MSG]"):
                temp_str = line.strip()[11:].strip()
                temp_array = temp_str.split(',')
                (name, arb_id, size, n_signals, dummy) = temp_array[0:5]
                if len(temp_array) > 5:
                    extended = temp_array[5]
                else:
                    extended = None
                if len(temp_array) > 6:
                    transmitters = temp_array[6].split()
                else:
                    transmitters = list()
                new_frame = db.add_frame(
                    Frame(
                        name,
                        size=int(size),
                        transmitters=transmitters))
                
                if is_j1939:
                    new_frame.arbitration_id.pgn = int(arb_id)
                else:
                    new_frame.arbitration_id = _arbitration_id(arb_id, extended)
                #   Frame(int(Id), name, size, transmitter))
                if extended == 'X':
                    logger.debug("Extended")
                    new_frame.arbitration_id.extended = True

            if line.startswith("[NODE]"):
                temp_str = line.strip()[6:].strip()
                bo_list = temp_str.split(',')
                for bo in bo_list:
                    db.add_ecu(Ecu(bo))

            if line.startswith("[START_SIGNALS]"):
                temp_str = line.strip()[15:].strip()
                temp_array = temp_str.split(',')
                (name, size, start_byte, start_bit, sign, max_val, min_val, byteorder,
                 offset, factor, unit, multiplex) = temp_array[0:12]
                min_val = float_factory(min_val) if min_val.strip() else None
                max_val = float_factory(max_val) if max_val.strip() else None
                factor = float_factory(factor)
                offset = float_factory(offset)

                # the receiving nodes are the remaining comma separated fields
                receiver = [ecu.strip() for ecu in temp_array[12:] if ecu.strip()]

                if multiplex == 'M':
                    multiplex = 'Multiplexor'
                elif len(multiplex.strip()) > 0:
                    multiplex = int(multiplex[1:])
                else:
                    multiplex = None

                is_float = False
                is_signed = False
                
                if sign == "U":
                    is_signed = False
                elif sign == "F" or sign == "D":
                    is_float = True
                else:
                    is_signed = True
                start_bit = int(start_bit)
                start_bit += (int(start_byte) - 1) * 8

                new_signal = new_frame.add_signal(
                    Signal(
                        name,
                        start_bit=int(start_bit),
                        size=int(size),
                        is_little_endian=(int(byteorder) == 1),
                        is_signed=is_signed,
                        factor=factor,
                        offset=offset,
                        min=min_val * factor if min_val is not None else None,
                        max=max_val * factor if max_val is not None else None,
                        unit=unit,
                        receivers=receiver,
                        is_float=is_float,
                        multiplex=multiplex))

                if int(byteorder) == 0:
                    # this is dummy here, because internal lsb is default - for now
                    new_signal.set_startbit(
                        start_bit, bitNumbering=1, startLittle=True)

            if line.startswith("[VALUE_DESCRIPTION]"):
                temp_str = line.strip()[19:].strip()
                regexp = re.compile("\"(.+)\" *, *(.+)")
                temp = regexp.match(temp_str)

                if temp:
                    new_signal.add_values(value=temp.group(2), valueName=temp.group(1))

        for frame in db.frames:
            # receiver is only given in the signals, so do propagate the receiver to the frame:
            frame.update_receiver()
    db.enum_attribs_to_values()
    start_value_define = db.signal_defines.get("GenSigStartValue")
    default_start_value = start_value_define.defaultValue if start_value_define is not None else None
    for frame in db.frames:
        frame.cycle_time = canmatrix.utils.decode_cycle_time(frame.attribute("GenMsgCycleTime", db=db))
        for signal in frame.signals:
            # no define default for signals: a GenSigCycleTime default would give signals
            # a cycle time the file never specified and change effective_cycle_time
            # (gcd over all cycle times) of frames that are correct today (#1087)
            signal.cycle_time = canmatrix.utils.decode_cycle_time(signal.attributes.get("GenSigCycleTime", 0))
            set_initial_value(signal, signal.attributes.get("GenSigStartValue", default_start_value))
    free_signals_dummy_frame = db.frame_by_name("VECTOR__INDEPENDENT_SIG_MSG")
    if free_signals_dummy_frame is not None and free_signals_dummy_frame.arbitration_id == 0x40000000:
        db.signals = free_signals_dummy_frame.signals
        db.remove_frame(free_signals_dummy_frame)
    return db


def dump(mydb, f, **options):
    # type: (canmatrix.CanMatrix, typing.IO, **typing.Any) -> None
    from canmatrix.formats import _validate_multiplex_export
    _validate_multiplex_export(mydb, "dbf", options)

    # create copy because export changes database
    db = copy.deepcopy(mydb)
    dbf_export_encoding = options.get("dbfExportEncoding", 'iso-8859-1')
    ignore_encoding_errors = options.get("ignoreEncodingErrors", "strict")
    db.enum_attribs_to_keys()
    free_signals_dummy_frame = None
    if len(db.signals) > 0:
        free_signals_dummy_frame = Frame("VECTOR__INDEPENDENT_SIG_MSG")
        # set arbitration id manualy, constructor would not allow this special id
        free_signals_dummy_frame.arbitration_id.extended = True
        free_signals_dummy_frame.arbitration_id.id = 0x40000000
        free_signals_dummy_frame.signals = db.signals
        db.add_frame(free_signals_dummy_frame)

    out_str = """//******************************BUSMASTER Messages and signals Database ******************************//

[DATABASE_VERSION] 1.3

[PROTOCOL] CAN

[BUSMASTER_VERSION] [3.2.2]
[NUMBER_OF_MESSAGES] """

    out_str += str(len(db.frames)) + "\n"

    cycle_times_of_all_frames = [x.cycle_time for x in db.frames]
    if len(cycle_times_of_all_frames) > 0 and max(cycle_times_of_all_frames ) > 0:
        db.add_frame_defines("GenMsgCycleTime", 'INT 0 65535')

    cycle_times_of_all_singals = [x.cycle_time for y in db.frames for x in y.signals]
    if len(cycle_times_of_all_singals) > 0 and max(cycle_times_of_all_singals) > 0:
        db.add_signal_defines("GenSigCycleTime", 'INT 0 65535')

    for frame in db.frames:
        for signal in frame.signals:
            if signal.factor == 0:
                signal.factor = 1
    # the define has to exist before the attributes of the first signal are set
    start_value_define = db.signal_defines.get("GenSigStartValue")
    # signals without min/max limits are skipped: phys2raw() cannot validate against
    # None limits, and per decision #1107 they get no start value export (the attribute
    # write below is protected transitively via utils.start_value_is_exported)
    if any(signal.min is not None and signal.max is not None
           and (signal.phys2raw(None) != 0
                or canmatrix.utils.start_value_is_exported(signal, start_value_define))
           for frame in db.frames for signal in frame.signals):
        db.add_signal_defines("GenSigStartValue", 'FLOAT 0 100000000000')

    for frame in db.frames:
        if frame is not free_signals_dummy_frame:
            canmatrix.utils.set_cycle_time_attribute(frame, "GenMsgCycleTime", db)
        for signal in frame.signals:
            canmatrix.utils.set_cycle_time_attribute(signal, "GenSigCycleTime", db)
            if "GenSigStartValue" in db.signal_defines:
                if canmatrix.utils.start_value_is_exported(signal, db.signal_defines["GenSigStartValue"]):
                    signal.add_attribute("GenSigStartValue", signal.phys2raw(None))

    # Frames
    for frame in db.frames:
        if frame.is_complex_multiplexed:
            logger.error("export complex multiplexers is not supported - ignoring frame " + frame.name)
            continue

        # Name unMsgId m_ucLength m_ucNumOfSignals m_cDataFormat m_cFrameFormat? m_txNode
        # m_cDataFormat Data format: 1-Intel, 0-Motorola.
        # cFrameFormat Standard 'S' Extended 'X'
        extended = 'X' if frame.arbitration_id.extended == 1 else 'S'
        out_str += "[START_MSG] " + frame.name + \
            ",%d,%d,%d,0,%c," % (frame.arbitration_id.id, frame.size, len(frame.signals), extended)
        if not frame.transmitters:
            frame.add_transmitter("Vector__XXX")
# DBF does not support multiple Transmitters
        out_str += frame.transmitters[0] + "\n"

        for signal in frame.signals:
            # m_acName ucLength m_ucWhichByte m_ucStartBit
            # m_ucDataFormat m_fOffset m_fScaleFactor m_acUnit m_acMultiplex m_rxNode
            # m_ucDataFormat
            which_byte = int(
                math.floor(
                    signal.get_startbit(
                        bit_numbering=1,
                        start_little=True) /
                    8) +
                1)
            sign = 'I'

            if not signal.is_signed:
                sign = 'U'
            
            if signal.is_float:
                if signal.size > 32:
                    sign = 'D'
                else:
                    sign = 'F'

            # max / factor is rarely exact (0.7 / 0.1 == 6.999999999999999): a few ulp (~2e-16 each) of slack
            rel_tol = 0 if signal.factor == 1 else 1e-15

            # min/max not specified (None) -> empty cell each, no calc_min()/calc_max()
            # fallback (decision #1107); min and max are separate cells here, so each
            # is empty independently
            min_value, max_value = canmatrix.formats.xls_common.min_max_or_empty(signal)
            max_cell = _format_number(float(max_value) / float(signal.factor), rel_tol) if max_value != "" else ""
            min_cell = _format_number(float(min_value) / float(signal.factor), rel_tol) if min_value != "" else ""

            out_str += "[START_SIGNALS] " + signal.name \
                       + ",%d,%d,%d,%c," % (signal.size,
                                            which_byte,
                                            int(signal.get_startbit(bit_numbering=1,
                                                                    start_little=True)) % 8,
                                            sign) + '{},{}'.format(max_cell, min_cell)

            out_str += ",%d,%s,%s" % (signal.is_little_endian, signal.offset, signal.factor)
            multiplex = ""
            if signal.multiplex is not None:
                if signal.multiplex == 'Multiplexor':
                    multiplex = 'M'
                else:
                    multiplex = 'm' + str(signal.multiplex)

            out_str += "," + signal.unit + ",%s," % multiplex + \
                ','.join(signal.receivers) + "\n"

            if len(signal.values) > 0:
                for value, name in sorted(list(signal.values.items())):
                    out_str += '[VALUE_DESCRIPTION] "' + \
                        name + '",' + str(value) + '\n'

        out_str += "[END_MSG]\n\n"

    # Board units
    out_str += "[NODE] "
    count = 1
    for ecu in db.ecus:
        out_str += ecu.name
        if count < len(db.ecus):
            out_str += ","
        count += 1
    out_str += "\n"

    out_str += "[START_DESC]\n\n"

    # BU-descriptions
    out_str += "[START_DESC_MSG]\n"
    for frame in db.frames:
        if frame.comment is not None:
            comment = frame.comment.replace("\n", " ")
            out_str += "%d %s " % (frame.arbitration_id.id, _frame_format(frame)) + '"' + comment + '";\n'

    out_str += "[END_DESC_MSG]\n"

    # Frame descriptions
    out_str += "[START_DESC_NODE]\n"
    for ecu in db.ecus:
        if ecu.comment is not None:
            comment = ecu.comment.replace("\n", " ")
            out_str += ecu.name + ' "' + comment + '";\n'

    out_str += "[END_DESC_NODE]\n"

    # signal descriptions
    out_str += "[START_DESC_SIG]\n"
    for frame in db.frames:
        if frame.is_complex_multiplexed:
            continue

        for signal in frame.signals:
            if signal.comment is not None:
                comment = signal.comment.replace("\n", " ")
                out_str += "%d %s " % (frame.arbitration_id.id, _frame_format(frame)) + signal.name + ' "' + comment + '";\n'

    out_str += "[END_DESC_SIG]\n"
    out_str += "[END_DESC]\n\n"

    out_str += "[START_PARAM]\n"

    # db-parameter
    out_str += "[START_PARAM_NET]\n"
    for (data_type, define) in sorted(list(db.global_defines.items())):
        out_str += encode_define(data_type, define)
    out_str += "[END_PARAM_NET]\n"

    # bu-parameter
    out_str += "[START_PARAM_NODE]\n"
    for (data_type, define) in sorted(list(db.ecu_defines.items())):
        out_str += encode_define(data_type, define)
    out_str += "[END_PARAM_NODE]\n"

    # frame-parameter
    out_str += "[START_PARAM_MSG]\n"
    for (data_type, define) in sorted(list(db.frame_defines.items())):
        out_str += encode_define(data_type, define)
    out_str += "[END_PARAM_MSG]\n"

    # signal-parameter
    out_str += "[START_PARAM_SIG]\n"
    for (data_type, define) in list(db.signal_defines.items()):
        out_str += encode_define(data_type, define)
    out_str += "[END_PARAM_SIG]\n"

    out_str += "[START_PARAM_VAL]\n"
    # network attributes:
    out_str += "[START_PARAM_NET_VAL]\n"
    for attrib, val in sorted(list(db.attributes.items())):
        out_str += '"' + attrib + '","' + val + '"\n'
    out_str += "[END_PARAM_NET_VAL]\n"

    # board unit attributes:
    out_str += "[START_PARAM_NODE_VAL]\n"
    for ecu in db.ecus:
        for attrib, val in sorted(list(ecu.attributes.items())):
            out_str += ecu.name + ',"' + attrib + '","' + val + '"\n'
    out_str += "[END_PARAM_NODE_VAL]\n"

    # messages-attributes:
    out_str += "[START_PARAM_MSG_VAL]\n"
    for frame in db.frames:
        if frame.is_complex_multiplexed:
            continue

        for attrib, val in sorted(list(frame.attributes.items())):
            out_str += "%d,%s," % (frame.arbitration_id.id, _frame_format(frame)) + '"' + attrib + '","' + val + '"\n'
    out_str += "[END_PARAM_MSG_VAL]\n"

    # signal-attributes:
    out_str += "[START_PARAM_SIG_VAL]\n"
    for frame in db.frames:
        if frame.is_complex_multiplexed:
            continue

        for signal in frame.signals:
            for attrib, val in sorted(list(signal.attributes.items())):
                out_str += "%d,%s," % (frame.arbitration_id.id, _frame_format(frame)) + signal.name + \
                    ',"' + attrib + '","' + val + '"\n'
    out_str += "[END_PARAM_SIG_VAL]\n"
    out_str += "[END_PARAM_VAL]\n"
    f.write(out_str.encode(dbf_export_encoding, ignore_encoding_errors))
