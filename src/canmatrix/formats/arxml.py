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
# this script exports arxml-files from a canmatrix-object
# arxml-files are the can-matrix-definitions and a lot more in AUTOSAR-Context
# currently Support for Autosar 3.2 and 4.0-4.3 is planned
# AUTOSAR 4.2.2 is partial support -> 2024/05/20
from __future__ import annotations

import copy
import decimal
import itertools
import logging
import re
import typing
from builtins import *

import canmatrix.Endpoint
import canmatrix.cancluster
import canmatrix.types
import canmatrix.utils
import lxml.etree
from canmatrix.ArbitrationId import ArbitrationId
from canmatrix.AutosarE2EProperties import AutosarE2EProperties
from canmatrix.AutosarSecOCProperties import AutosarSecOCProperties
from canmatrix._canmatrix import CanMatrix, matrix_class
from canmatrix.Define import Define
from canmatrix.Ecu import Ecu
from canmatrix.Endpoint import Endpoint
from canmatrix.FloatFactory import FloatFactory
from canmatrix.Frame import Frame
from canmatrix.Pdu import Pdu
from canmatrix.Signal import Signal
from canmatrix.exceptions import UnsupportedMultiplexError

logger = logging.getLogger(__name__)

clusterExporter = 1
clusterImporter = 1


# for typing only: without lxml stubs mypy cannot know the element API, so
# elements are honestly typed as Any (same pattern as kcd/fibex, #1107).
# The runtime class is kept separately for the isinstance() checks.
_Element = typing.Any
_LxmlElement = lxml.etree._Element
_MultiplexId = typing.Union[str, int, None]
_FloatFactory = typing.Callable[[typing.Any], typing.Any]


class Earxml:
    def __init__(self, preferred_languages="EN,DE"):
        self.xml_element_cache = dict()  # type: typing.Dict[str, _Element]
        self.path_cache = {}
        self.sn_cache = {}
        self.preferred_languages = preferred_languages

    def fill_caches(self, start_element=None, ar_path=""):
        if start_element is None:
            start_element = self.root
            self.path_cache = {}
        if start_element.tag == self.ns + "SHORT-NAME":
            self.sn_cache[start_element.getparent()] = start_element.text
            return start_element.text
        for sub_element in start_element:
            text = sub_element.text
            if text is not None and len(text) > 0 and text.startswith('/'):
                if text not in self.path_cache:
                    self.path_cache[text] = []
                self.path_cache[text].append(sub_element)
            new_ar_path = self.fill_caches(sub_element, ar_path)
            if new_ar_path != "":
                ar_path += '/' + new_ar_path
                self.xml_element_cache[ar_path] = start_element
        return ''

    def open(self, filename):
        self.tree = lxml.etree.parse(filename)
        self.root = self.tree.getroot()  # type: _Element

        self.ns = "{" + self.tree.xpath('namespace-uri(.)') + "}"  # type: str
        self.nsp = self.tree.xpath('namespace-uri(.)')
        self.fill_caches()

    def findall(self, xpath, start_element=None):
        if start_element is None:
            start_element = self.root
        return start_element.findall('.//' + self.ns + xpath)

    def find(self, xpath, start_element=None):
        if start_element is None:
            start_element = self.root
        return start_element.find('.//' + self.ns + xpath)

    @staticmethod
    def ar_path_to_x_path(ar_path, dest_element=None):
        # type: (str, typing.Optional[str]) -> str
        """Get path in translation-dictionary."""
        ar_path_elements = ar_path.strip('/').split('/')
        xpath = "."

        for element in ar_path_elements[:-1]:
            xpath += "//A:SHORT-NAME[text()='" + element + "']/.."
        if dest_element:
            xpath += "//A:" + dest_element + "/A:SHORT-NAME[text()='" + ar_path_elements[-1] + "']/.."
        else:
            xpath += "//A:SHORT-NAME[text()='" + ar_path_elements[-1] + "']/.."

        return xpath

    def get_short_name_path_of_element(self, xml_element):
        path = ""
        while xml_element != self.root:
            current_short_name = self.get_short_name(xml_element)
            if len(current_short_name) > 0:
                path = "/" + current_short_name + path
            xml_element = xml_element.getparent()
        return path.strip()

    def get_referencable_parent(self, xml_element):
        path = ""
        while xml_element != self.root:
            current_short_name = self.get_short_name(xml_element)
            if len(current_short_name) > 0:
                return xml_element
            xml_element = xml_element.getparent()
        return xml_element

    def get_parent_with_name(self, xml_element, tag_name):
        while xml_element != self.root:
            if xml_element.tag == self.ns + tag_name:
                return xml_element
            xml_element = xml_element.getparent()
        return None

    def find_references_of_type(self, element, xml_tag, referencable_parent=False):
        referencing_elements = []
        current_ar_path = self.get_short_name_path_of_element(element)

        for reference in self.path_cache[current_ar_path]:
            element = self.get_referencable_parent(reference)
            if element.tag == self.ns + xml_tag:
                referencing_elements.append(reference)
        if referencable_parent:
            referencing_elements = [self.get_referencable_parent(a) for a in referencing_elements]
        return referencing_elements

    def get_short_name_path(self, shortname_path):
        if shortname_path in self.xml_element_cache:
            return self.xml_element_cache[shortname_path]

    def get_short_name(self, element):
        # type: (_Element, typing.Optional[_Element]) -> str
        """Get element short name."""
        return self.sn_cache.get(element, "")

    def follow_ref(self, start_element, element_name):
        if start_element is None:  # find() would search the whole document
            return None
        ref_element = self.find(element_name, start_element)
        if ref_element is None:
            return None
        target_element = self.get_short_name_path(ref_element.text)
        return target_element

    def follow_all_ref(self, start_element, element_name):
        if start_element is None:
            return []
        ref_elements = self.findall(element_name, start_element)
        if ref_elements is None:
            return None
        target_elements = [self.get_short_name_path(item.text) for item in ref_elements]
        return target_elements

    def get_all_sub_by_name(self, start_element, name):
        return self.findall(name, start_element)

    def get_sub_by_name(self, start_element, name):
        return self.find(name, start_element)

    def find_children_by_path(self, from_element, path):
        # type: (_Element, _Element, str) -> typing.Sequence[_Element]
        path_elements = path.split('/')
        element = from_element
        for element_name in path_elements[:-1]:
            element = self.get_child(element, element_name)
        children = self.get_children(element, path_elements[-1])
        return children

    def get_element_name(self, parent):
        # type: (_Element, typing.Optional[_Element]) -> str
        """Get element short name."""
        name = self.find('SHORT-NAME', parent)
        if name is not None and name.text is not None:
            return name.text
        return ""

    def get_child(self, parent, tag_name):
        # type: (_Element, _Element, str) -> typing.Optional[_Element]
        """Get first sub-child or referenced sub-child with given name."""
        # logger.debug("get_child: " + tag_name)
        if parent is None:
            return None
        ret = self.find(tag_name, parent)
        if ret is None:  # no direct element - try reference
            reference = self.find(tag_name + '-REF', parent)
            if reference is not None:
                # ret = self.get_short_name_path(reference.text)
                raise Exception("use follow_ref!")
        return ret

    def get_children(self, parent, tag_name):
        # type: (_Element, typing.Optional[_Element], str) -> typing.Sequence[_Element]
        if parent is None:
            return []
        ret = self.findall(tag_name, parent)
        if not ret:  # no direct element - get references
            ret_list = self.findall(tag_name + '-REF', parent)
            ret = [self.get_short_name_path(item.text) for item in ret_list]
            if len(ret) > 0:
                raise Exception("use follow_all_ref!")
        return ret

    def get_element_desc(self, element):
        # type: (_Element, _Element) -> str
        """Get element description from XML."""
        desc = self.get_child(element, "DESC")
        txt = None
        for lang in self.preferred_languages:
            if txt is None:
                txt = self.get_child(desc, f'L-2[@L="{lang}"]')
                if txt is None:
                    break
        if txt is None:
            txt = self.get_child(desc, 'L-2')
        if txt is not None:
            return txt.text
        else:
            return ""

    def get_ecu_instance(self, element):
        # type: (_Element) -> typing.Union[_Element, None]
        if element is not None:
            if element.tag.replace(self.ns, "") == "ECU-INSTANCE":
                return element
            else:
                return self.get_ecu_instance(element.getparent())
        else:
            return None

    def selector(self, start_element, selector):
        start_pos = 0
        token = ""
        result_list = [start_element]
        last_found_token = 0
        while start_pos < len(selector):
            token_match = re.search(r'//|/|>>|>|<<|<|#|:|$', selector[start_pos:])
            found_token = token_match.span()

            if start_pos > 0:  # at least one Token found...
                value = selector[last_found_token:start_pos + found_token[0]]
                if token == "//":
                    result_list = [c for a in result_list for c in self.findall(value, a)]
                elif token == "/":
                    if value == "..":
                        result_list = [self.get_referencable_parent(a.getparent()) for a in result_list]
                    else:
                        result_list = [self.get_sub_by_name(a, value) for a in result_list]
                elif token == ">>":
                    result_list = [self.xml_element_cache[a.text][0].getparent() for start in result_list for a in
                                   self.get_all_sub_by_name(start, value) if a.text in self.xml_element_cache]
                elif token == ">":
                    result_list = [self.xml_element_cache[self.get_sub_by_name(a, value).text][0].getparent() for a in result_list
                                   if self.get_sub_by_name(a, value) is not None and self.get_sub_by_name(a, value).text in self.xml_element_cache]
                elif token == "<<":
                    result_list = [c for a in result_list for c in
                                   self.find_references_of_type(a, value, referencable_parent=True)]
                elif token == "<":
                    result_list = [self.find_references_of_type(a, value, referencable_parent=True)[0]
                                   for a in result_list
                                   if len(self.find_references_of_type(a, value, referencable_parent=True)) > 0]
                elif token == ":":
                    filtered_results = []
                    for item in result_list:
                        if value == item.text:
                            filtered_results.append(item)
                    result_list = filtered_results

                elif token == "#":
                    sn_snippets = value.split("|")
                    filtered_results = []
                    for tag in result_list:
                        sn = self.get_short_name(tag)
                        for test_name in sn_snippets:
                            if test_name in sn:
                                filtered_results.append(tag)
                    result_list = filtered_results

                result_list = list(set(result_list))
                if None in result_list:
                    result_list.remove(None)

            last_found_token = found_token[1] + start_pos
            token = selector[start_pos + found_token[0]:start_pos + found_token[1]]
            start_pos += found_token[1]
        return sorted(result_list, key=lambda element: element.sourceline)


class AutosarBasePlatformTypes():
    """handing/helper for autosar Platform Types
    see autosar document-No 48 'Specification of Platform Types' """
    _encoding_VOID = 'VOID'
    _encoding_BOOLEAN = 'BOOLEAN'
    _encoding_IEEE753 = 'IEEE754'
    _encoding_2C = '2C'
    _encoding_None = 'NONE'
    _base_types = {
        '/AUTOSAR_Platform/BaseTypes/dtRef_const_VOID': ('dtRef_const_VOID', _encoding_VOID),
        '/AUTOSAR_Platform/BaseTypes/dtRef_VOID': ('dtRef_VOID', _encoding_VOID),
        '/AUTOSAR_Platform/BaseTypes/boolean': ('boolean', _encoding_BOOLEAN),
        '/AUTOSAR_Platform/BaseTypes/float32': ('float32', _encoding_IEEE753),
        '/AUTOSAR_Platform/BaseTypes/float64': ('float64', _encoding_IEEE753),
        '/AUTOSAR_Platform/BaseTypes/sint8': ('sint8', _encoding_2C),
        '/AUTOSAR_Platform/BaseTypes/sint16': ('sint16', _encoding_2C),
        '/AUTOSAR_Platform/BaseTypes/sint32': ('sint32', _encoding_2C),
        '/AUTOSAR_Platform/BaseTypes/uint8': ('uint8', _encoding_None),
        '/AUTOSAR_Platform/BaseTypes/uint16': ('uint16', _encoding_None),
        '/AUTOSAR_Platform/BaseTypes/uint32': ('uint32', _encoding_None),
    }

    @classmethod
    def _get_reference_of_element(cls, element: _Element|str):
        if isinstance(element, _LxmlElement):
            return element.text
        else:
            return element

    @classmethod
    def datatype_by_ref(cls, basetype_ref: _Element|str):
        _definition = cls._base_types.get(cls._get_reference_of_element(basetype_ref), None)
        return _definition[0] if _definition is not None else None

    @classmethod
    def encoding_by_ref(cls, basetype_ref: _Element|str):
        _definition = cls._base_types.get(cls._get_reference_of_element(basetype_ref), None)
        return _definition[1] if _definition is not None else None


def _format_scaling(number):
    # Keep the one-decimal spelling only when it represents the value exactly.
    compact = "%.1f" % number
    if decimal.Decimal(compact) == number:
        return compact
    return str(number)


def _declared_limits(signal):
    # type: (canmatrix.Signal) -> typing.Optional[typing.Tuple]
    """Get the min and max of a signal that narrow its raw range, or None.

    A signal whose limits cover the whole raw range needs no DATA-CONSTR: the limits in
    its compu method already describe it, and the loader derives the same values.
    """
    if signal.min is None or signal.max is None:
        return None
    if signal.is_float:
        # without a DATA-CONSTR the loader falls back to calc_min() and calc_max(), which
        # treat the raw value as an integer, so any other limits of a float signal are declared
        if signal.min != signal.calc_min() or signal.max != signal.calc_max():
            return signal.min, signal.max
        return None
    if signal.min > signal.calc_min() or signal.max < signal.calc_max():
        return signal.min, signal.max
    return None


def _raw_start_value(signal):
    # type: (canmatrix.Signal) -> typing.Optional[canmatrix.types.RawValue]
    """Get the raw start value of a signal, or None if it does not fit into the signal."""
    # phys2raw() warns about values outside of the limits, but "not available" often is such a value
    factory = signal.float_factory
    raw_value = (factory(signal.initial_value) - factory(signal.offset)) / factory(signal.factor)
    if not signal.is_float:
        raw_value = int(round(raw_value))
        lowest, highest = signal.calculate_raw_range()
        if not lowest <= raw_value <= highest:
            return None
    return raw_value


def create_sub_element(parent, element_name, text=None, dest=None):
    # type: (_Element, str, typing.Optional[str], typing.Optional[str]) -> _Element
    sn = lxml.etree.SubElement(parent, element_name)
    if text is not None:
        sn.text = str(text)
    if dest is not None:
        sn.set("DEST", dest)
    return sn

def add_base_type(elements, signal):
    # type: (_Element, Signal) -> str
    """Create the SW-BASE-TYPE of a signal if it does not exist yet, and return its name."""
    base_type, size = get_base_type_of_signal(signal)
    if not element_exists(elements, 'SW-BASE-TYPE', base_type):
        sw_base_type = create_sub_element(elements, 'SW-BASE-TYPE')
        create_sub_element(sw_base_type, 'SHORT-NAME', base_type)
        create_sub_element(sw_base_type, 'CATEGORY', 'FIXED_LENGTH')
        create_sub_element(sw_base_type, 'BASE-TYPE-SIZE', str(size))
        if signal.is_float:
            create_sub_element(sw_base_type, 'BASE-TYPE-ENCODING', 'IEEE754')
        else:
            create_sub_element(sw_base_type, 'BASE-TYPE-ENCODING', '2C' if signal.is_signed else 'NONE')
    return base_type


def element_exists(parent, element_name, short_name):
    for element in parent.iter(element_name):
        for item in element.iter('SHORT-NAME'):
            if item.text == short_name:
                return True
    return False


def get_signal_paths(dbs):
    # type: (typing.Mapping[str, CanMatrix]) -> typing.Dict[int, str]
    """Get the path of each signal and signal group for the export, by the id of the object.

    The path is relative to the packages ISignal, Signal, DataType, Semantics and Unit. The last part has to be
    the name of the signal. If another signal has the same name, a sub package named after the frame is added."""
    paths = {}  # type: typing.Dict[int, str]
    used = set()  # type: typing.Set[str]
    for db in dbs.values():
        for frame in db.frames:
            # mypy joins Signal and SignalGroup to object here; both carry .name
            for item in typing.cast(typing.Iterable[typing.Any], itertools.chain(frame.signals, frame.signalGroups)):
                path = item.name
                package = "FRAME_" + frame.name
                while path in used:
                    path = "{}/{}".format(package, item.name)
                    package += "_"
                used.add(path)
                paths[id(item)] = path
    return paths


def get_sub_packages(ar_package):
    # type: (_Element) -> _Element
    tag = 'AR-PACKAGES' if ar_package.getparent().tag == 'AR-PACKAGES' else 'SUB-PACKAGES'  # AR4 or AR3
    sub_packages = ar_package.find(tag)
    return create_sub_element(ar_package, tag) if sub_packages is None else sub_packages


def get_elements_for_path(ar_package, path):
    # type: (_Element, str) -> _Element
    """Get the ELEMENTS node that belongs to a path of get_signal_paths."""
    package_name = path.rpartition("/")[0]
    if not package_name:
        return ar_package.find('ELEMENTS')
    sub_packages = get_sub_packages(ar_package)
    for sub_package in reversed(sub_packages):
        if sub_package.findtext('SHORT-NAME') == package_name:
            return sub_package.find('ELEMENTS')
    sub_package = create_sub_element(sub_packages, 'AR-PACKAGE')
    create_sub_element(sub_package, 'SHORT-NAME', package_name)
    return create_sub_element(sub_package, 'ELEMENTS')


def get_base_type_of_signal(signal):
    # type: (Signal) -> typing.Tuple[str, int]
    """Get signal arxml-type and size based on the Signal properties."""
    if signal.is_float:
        if signal.size > 32:
            create_type = "double"
            size = 64
        else:
            create_type = "single"
            size = 32
    else:
        if signal.size > 32:
            if signal.is_signed:
                create_type = "sint64"
            else:
                create_type = "uint64"
            size = 64
        elif signal.size > 16:
            if signal.is_signed:
                create_type = "sint32"
            else:
                create_type = "uint32"
            size = 32
        elif signal.size > 8:
            if signal.is_signed:
                create_type = "sint16"
            else:
                create_type = "uint16"
            size = 16
        else:
            if signal.is_signed:
                create_type = "sint8"
            else:
                create_type = "uint8"
            size = 8
    return create_type, size


_MAX_MULTIPLEX_ALTERNATIVES = 65536


def _unsupported_multiplex(frame, reason):
    return UnsupportedMultiplexError(
        "ARXML cannot represent multiplexing in frame {} without loss: {}".format(
            frame.name, reason))


def _multiplex_children(frame, index):
    """Build the parent-to-children index required by the ARXML writer."""
    children = {None: list(index["roots"])}
    for signal in frame.signals:
        signal_conditions = index["conditions"][id(signal)]
        if not signal_conditions:
            if not signal.is_multiplexer:
                children[None].append(signal)
            continue
        for condition in signal_conditions:
            children.setdefault(condition.parent, []).append(signal)
    return children


def _prepare_multiplex_export(frame):
    """Validate and index the subset of the multiplex model representable in ARXML."""
    has_multiplexing = frame.is_complex_multiplexed or any(
        signal.is_multiplexer or signal.mux_val is not None or signal.get_multiplexer_conditions()
        for signal in frame.signals
    )
    if not has_multiplexing:
        return None
    if frame.is_complex_multiplexed and not any(
            signal.is_multiplexer or signal.get_multiplexer_conditions() for signal in frame.signals):
        raise _unsupported_multiplex(frame, "the complex-multiplexed flag has no selector relationships")
    if frame.signalGroups:
        raise _unsupported_multiplex(frame, "signal groups combined with multiplexing are not supported")
    if frame.pdus:
        raise _unsupported_multiplex(frame, "PDU containers combined with multiplexing are not supported")

    frame.validate_multiplexing()
    index = frame._multiplex_index()
    conditions = index["conditions"]
    children = _multiplex_children(frame, index)
    for signal in frame.signals:
        if len(conditions[id(signal)]) > 1:
            raise _unsupported_multiplex(
                frame, "signal {} has multi-parent AND conditions".format(signal.name))
    for selector in index["selectors"]:
        if selector.is_float or selector.is_signed:
            raise _unsupported_multiplex(
                frame, "selector {} must be an unsigned integer".format(selector.name))
        if selector.size <= 0:
            raise _unsupported_multiplex(frame, "selector {} has no bits".format(selector.name))
        if selector.size > 64:
            raise _unsupported_multiplex(frame, "selector {} is wider than 64 bits".format(selector.name))

    alternatives = {}
    alternative_count = 0
    for selector in index["selectors"]:
        maximum = (1 << selector.size) - 1
        by_value = {}
        for child in children.get(selector.name, []):
            condition = conditions[id(child)][0]
            for minimum, maximum_in_range in condition.value_ranges:
                if minimum < 0 or maximum_in_range > maximum:
                    raise _unsupported_multiplex(
                        frame,
                        "values {}-{} for signal {} exceed selector {} raw range 0-{}".format(
                            minimum, maximum_in_range, child.name, selector.name, maximum))
                for value in range(minimum, maximum_in_range + 1):
                    by_value.setdefault(value, [])
                    if child not in by_value[value]:
                        by_value[value].append(child)
        for value, active_children in by_value.items():
            nested_selectors = [signal for signal in active_children if signal.is_multiplexer]
            if len(nested_selectors) > 1:
                raise _unsupported_multiplex(
                    frame,
                    "selector value {} of {} activates multiple nested selectors".format(
                        value, selector.name))
        alternatives[selector.name] = sorted(by_value.items())
        alternative_count += len(by_value)
        if alternative_count > _MAX_MULTIPLEX_ALTERNATIVES:
            raise _unsupported_multiplex(
                frame, "more than {} expanded selector values".format(_MAX_MULTIPLEX_ALTERNATIVES))

    roots = index["roots"]
    static_signals = [signal for signal in children[None] if not signal.is_multiplexer]
    plan = {
        "index": index,
        "alternatives": alternatives,
        "serial": 0,
        "top_level": [],
    }
    if len(roots) == 1:
        plan["top_level"].append({
            "name": "PDU_{}".format(frame.name),
            "selector": roots[0],
            "signals": [],
            "static_signals": static_signals,
            "start": 0,
            "length": frame.size,
        })
        return plan

    def descendant_signals(root):
        result = [root]
        queue = [root]
        while queue:
            parent = queue.pop(0)
            for child in children.get(parent.name, []):
                result.append(child)
                if child.is_multiplexer:
                    queue.append(child)
        return result

    groups = [(root, descendant_signals(root)) for root in roots]
    if static_signals:
        groups.append((None, static_signals))
    layout = frame.get_frame_layout()
    occupied_bytes = []
    for root, signals in groups:
        signal_ids = {id(signal) for signal in signals}
        bits = [bit for bit, bit_signals in enumerate(layout)
                if any(id(signal) in signal_ids for signal in bit_signals)]
        if not bits:
            raise _unsupported_multiplex(frame, "a root selector or static group occupies no bits")
        first_byte = min(bits) // 8
        end_byte = max(bits) // 8 + 1
        occupied_bytes.append((first_byte, end_byte, root, signals))
    occupied_bytes.sort(key=lambda item: item[0])
    for previous, current in zip(occupied_bytes, occupied_bytes[1:]):
        if current[0] < previous[1]:
            raise _unsupported_multiplex(
                frame,
                "independent roots and static signals must occupy disjoint whole bytes; "
                "{} and {} share byte {}".format(
                    previous[2].name if previous[2] is not None else "static signals",
                    current[2].name if current[2] is not None else "static signals",
                    current[0]))
    for first_byte, end_byte, root, signals in occupied_bytes:
        plan["top_level"].append({
            "name": "PDU_{}_{}".format(frame.name, root.name if root is not None else "Static"),
            "selector": root,
            "signals": signals if root is None else [],
            "static_signals": [],
            "start": first_byte * 8,
            "length": end_byte - first_byte,
        })
    return plan


def _prepare_multiplex_exports(dbs):
    plans = {}
    for db in dbs.values():
        for frame in db.frames:
            plan = _prepare_multiplex_export(frame)
            if plan is not None:
                plans[id(frame)] = plan
    return plans


def _new_multiplex_pdu_name(frame, plan, role):
    plan["serial"] += 1
    return "PDU_{}_{}_{}".format(frame.name, role, plan["serial"])


def _create_pdu_shell(elements, name, length, ar_version, multiplexed=False):
    if multiplexed:
        pdu = create_sub_element(elements, 'MULTIPLEXED-I-PDU')
    elif ar_version[0] == "3":
        pdu = create_sub_element(elements, 'SIGNAL-I-PDU')
    else:
        pdu = create_sub_element(elements, 'I-SIGNAL-I-PDU')
    create_sub_element(pdu, 'SHORT-NAME', name)
    create_sub_element(pdu, 'LENGTH', str(length * 8 if ar_version[0] == "3" else length))
    return pdu


def _parse_integer(text):
    # type: (str) -> int
    """Parse an integer of AUTOSAR, which can be decimal, hexadecimal (0x), binary (0b) or octal (leading 0)."""
    text = text.strip()
    if re.match(r"[+-]?0[0-7]+$", text):
        return int(text, 8)
    return int(text, 0)


def _create_cyclic_timing(pdu, cycle_time, ar_version):
    # type: (_Element, int, str) -> None
    """Add the cycle time in ms to a PDU. AUTOSAR orders it after the length and before the signals."""
    if ar_version[0] == "3":
        parent = create_sub_element(pdu, 'I-PDU-TIMING-SPECIFICATION')
        period_tag = 'REPEATING-TIME'
    else:
        parent = pdu
        for tag in ('I-PDU-TIMING-SPECIFICATIONS', 'I-PDU-TIMING', 'TRANSMISSION-MODE-DECLARATION',
                    'TRANSMISSION-MODE-TRUE-TIMING'):
            parent = create_sub_element(parent, tag)
        period_tag = 'TIME-PERIOD'
    cyclic_timing = create_sub_element(parent, 'CYCLIC-TIMING')
    period = create_sub_element(cyclic_timing, period_tag)
    create_sub_element(period, 'VALUE', str(cycle_time / 1000))


def _create_signal_to_pdu_mapping(parent, signal, signal_paths, ar_version, start_offset=0):
    signal_to_pdu_mapping = create_sub_element(parent, 'I-SIGNAL-TO-I-PDU-MAPPING')
    create_sub_element(signal_to_pdu_mapping, 'SHORT-NAME', signal.name)
    if ar_version[0] == "3":
        if signal.is_little_endian:
            create_sub_element(signal_to_pdu_mapping, 'PACKING-BYTE-ORDER', 'MOST-SIGNIFICANT-BYTE-LAST')
        else:
            create_sub_element(signal_to_pdu_mapping, 'PACKING-BYTE-ORDER', 'MOST-SIGNIFICANT-BYTE-FIRST')
        signal_ref = create_sub_element(signal_to_pdu_mapping, 'SIGNAL-REF')
    else:
        signal_ref = create_sub_element(signal_to_pdu_mapping, 'I-SIGNAL-REF')
        if signal.is_little_endian:
            create_sub_element(signal_to_pdu_mapping, 'PACKING-BYTE-ORDER', 'MOST-SIGNIFICANT-BYTE-LAST')
        else:
            create_sub_element(signal_to_pdu_mapping, 'PACKING-BYTE-ORDER', 'MOST-SIGNIFICANT-BYTE-FIRST')
    signal_ref.text = "/ISignal/{0}".format(signal_paths[id(signal)])
    signal_ref.set('DEST', 'I-SIGNAL')
    start_position = signal.get_startbit(bit_numbering=1) - start_offset
    if start_position < 0:
        raise ValueError("Signal {} starts before its containing PDU".format(signal.name))
    create_sub_element(signal_to_pdu_mapping, 'START-POSITION', str(start_position))
    return signal_to_pdu_mapping


def _write_plain_multiplex_pdu(elements, frame, plan, top_level, name, signals,
                               signal_paths, ar_version, cycle_time=0):
    pdu = _create_pdu_shell(elements, name, top_level["length"], ar_version)
    if cycle_time:
        _create_cyclic_timing(pdu, cycle_time, ar_version)
    mappings = create_sub_element(
        pdu, 'SIGNAL-TO-PDU-MAPPINGS' if ar_version[0] == "3" else 'I-SIGNAL-TO-PDU-MAPPINGS')
    for signal in signals:
        _create_signal_to_pdu_mapping(mappings, signal, signal_paths, ar_version, top_level["start"])
    return pdu


def _write_multiplexed_pdu(elements, frame, plan, top_level, selector, name, static_signals,
                           signal_paths, ar_version, cycle_time=0):
    pdu = _create_pdu_shell(elements, name, top_level["length"], ar_version, multiplexed=True)
    selector_alternatives = plan["alternatives"].get(selector.name, [])
    if selector_alternatives:
        dynamic_parts = create_sub_element(pdu, 'DYNAMIC-PARTS')
        dynamic_part = create_sub_element(dynamic_parts, 'DYNAMIC-PART')
        dynamic_alternatives = create_sub_element(dynamic_part, 'DYNAMIC-PART-ALTERNATIVES')
        for value, active_children in selector_alternatives:
            nested_selectors = [signal for signal in active_children if signal.is_multiplexer]
            regular_signals = [signal for signal in active_children if not signal.is_multiplexer]
            if nested_selectors:
                nested_selector = nested_selectors[0]
                alternative_name = _new_multiplex_pdu_name(frame, plan, nested_selector.name)
                _write_multiplexed_pdu(
                    elements, frame, plan, top_level, nested_selector, alternative_name,
                    regular_signals, signal_paths, ar_version)
                dest = 'MULTIPLEXED-I-PDU'
            else:
                alternative_name = _new_multiplex_pdu_name(frame, plan, "Alternative")
                _write_plain_multiplex_pdu(
                    elements, frame, plan, top_level, alternative_name, regular_signals,
                    signal_paths, ar_version)
                dest = 'SIGNAL-I-PDU' if ar_version[0] == "3" else 'I-SIGNAL-I-PDU'
            alternative = create_sub_element(dynamic_alternatives, 'DYNAMIC-PART-ALTERNATIVE')
            create_sub_element(
                alternative, 'I-PDU-REF', text="/PDU/{}".format(alternative_name), dest=dest)
            create_sub_element(alternative, 'SELECTOR-FIELD-CODE', str(value))

    # AUTOSAR orders the selector field after dynamic parts and before static parts.
    create_sub_element(
        pdu, 'SELECTOR-FIELD-BYTE-ORDER',
        'MOST-SIGNIFICANT-BYTE-LAST' if selector.is_little_endian else 'MOST-SIGNIFICANT-BYTE-FIRST')
    create_sub_element(pdu, 'SELECTOR-FIELD-LENGTH', str(selector.size))
    selector_start = selector.get_startbit(bit_numbering=1) - top_level["start"]
    if selector_start < 0:
        raise _unsupported_multiplex(frame, "selector {} starts before its containing PDU".format(selector.name))
    create_sub_element(pdu, 'SELECTOR-FIELD-START-POSITION', str(selector_start))

    all_static_signals = [selector] + [signal for signal in static_signals if signal is not selector]
    if all_static_signals:
        static_name = _new_multiplex_pdu_name(frame, plan, "Static")
        _write_plain_multiplex_pdu(
            elements, frame, plan, top_level, static_name, all_static_signals, signal_paths, ar_version,
            cycle_time=cycle_time)
        static_parts = create_sub_element(pdu, 'STATIC-PARTS')
        static_part = create_sub_element(static_parts, 'STATIC-PART')
        create_sub_element(
            static_part, 'I-PDU-REF',
            text="/PDU/{}".format(static_name),
            dest='SIGNAL-I-PDU' if ar_version[0] == "3" else 'I-SIGNAL-I-PDU')
    return pdu


def _write_multiplex_frame_pdus(elements, frame, plan, signal_paths, ar_version):
    for top_level in plan["top_level"]:
        if top_level["selector"] is None:
            _write_plain_multiplex_pdu(
                elements, frame, plan, top_level, top_level["name"], top_level["signals"],
                signal_paths, ar_version, cycle_time=frame.effective_cycle_time)
        else:
            _write_multiplexed_pdu(
                elements, frame, plan, top_level, top_level["selector"], top_level["name"],
                top_level["static_signals"], signal_paths, ar_version,
                cycle_time=frame.effective_cycle_time)


def _multiplex_pdu_dest(top_level, ar_version):
    if top_level["selector"] is not None:
        return 'MULTIPLEXED-I-PDU'
    return 'SIGNAL-I-PDU' if ar_version[0] == "3" else 'I-SIGNAL-I-PDU'


def _frame_port_name(frame, direction):
    # type: (Frame, str) -> str
    """Get the name of a port, it must differ from the other direction and from the ports of the signals."""
    return "FP_{}_{}".format(frame.name, direction)


def _signal_port_name(signal_path, direction):
    # type: (str, str) -> str
    return "SP_{}_{}".format(signal_path.replace('/', '_'), direction)


def _signal_triggering_name(signal_path):
    # type: (str) -> str
    return "ISIGNALTRIGG_{}".format(signal_path.replace('/', '_'))


def _frame_pdu_triggering_targets(frame, plan, ar_version):
    if plan is None:
        return [(
            "IPDUTRIGG_{0}".format(frame.name),
            "PDU_{0}".format(frame.name),
            'SIGNAL-I-PDU' if ar_version[0] == "3" else 'I-SIGNAL-I-PDU',
        )]
    targets = []
    multiple = len(plan["top_level"]) > 1
    for top_level in plan["top_level"]:
        if multiple:
            suffix = (top_level["selector"].name if top_level["selector"] is not None else "Static")
            triggering_name = "IPDUTRIGG_{}_{}".format(frame.name, suffix)
        else:
            triggering_name = "IPDUTRIGG_{0}".format(frame.name)
        targets.append((triggering_name, top_level["name"], _multiplex_pdu_dest(top_level, ar_version)))
    return targets


def dump(dbs, f, **options):
    # type: (typing.Mapping[str, CanMatrix], typing.IO, **str) -> None
    ar_version = options.get("arVersion", "4.1.0")
    multiplex_plans = _prepare_multiplex_exports(dbs)

    for name in dbs:
        db = dbs[name]
        for frame in db.frames:
            for signal in frame.signals:
                for rec in signal.receivers:
                    frame.add_receiver(rec.strip())

    signal_paths = get_signal_paths(dbs)

    if ar_version[0] == "3":
        xsi = 'http://www.w3.org/2001/XMLSchema-instance'
        root = lxml.etree.Element(
            'AUTOSAR',
            nsmap={
                None: 'http://autosar.org/' + ar_version,
                'xsi': xsi})
        root.attrib['{{{pre}}}schemaLocation'.format(
            pre=xsi)] = 'http://autosar.org/' + ar_version + ' AUTOSAR_' + ar_version.replace('.', '') + '.xsd'
        top_level_packages = create_sub_element(root, 'TOP-LEVEL-PACKAGES')
    else:
        xsi = 'http://www.w3.org/2001/XMLSchema-instance'
        root = lxml.etree.Element(
            'AUTOSAR',
            nsmap={
                None: "http://autosar.org/schema/r4.0",
                'xsi': xsi})
        root.attrib['{{{pre}}}schemaLocation'.format(
            pre=xsi)] = 'http://autosar.org/schema/r4.0 AUTOSAR_' + ar_version.replace('.', '-') + '.xsd'
        top_level_packages = create_sub_element(root, 'AR-PACKAGES')

    #
    # AR-PACKAGE Cluster
    #
    ar_package = create_sub_element(top_level_packages, 'AR-PACKAGE')
    create_sub_element(ar_package, 'SHORT-NAME', 'Cluster')
    elements = create_sub_element(ar_package, 'ELEMENTS')

    for name in dbs:
        db = dbs[name]
        # if len(name) == 0:
        #    (path, ext) = os.path.splitext(filename)
        #    bus_name = path
        # else:
        if len(name) > 0:
            bus_name = name
        else:
            bus_name = "CAN"

        can_cluster = create_sub_element(elements, 'CAN-CLUSTER')
        create_sub_element(can_cluster, 'SHORT-NAME', bus_name)
        if ar_version[0] == "3":
            # createSubElement(can_cluster, 'SPEED', '50000')
            physical_channels = create_sub_element(can_cluster, 'PHYSICAL-CHANNELS')
            physical_channel = create_sub_element(physical_channels, 'PHYSICAL-CHANNEL')
            create_sub_element(physical_channel, 'SHORT-NAME', 'CAN')
            frame_triggering = create_sub_element(physical_channel, 'FRAME-TRIGGERINGSS')
        else:
            can_cluster_variants = create_sub_element(can_cluster, 'CAN-CLUSTER-VARIANTS')
            can_cluster_conditional = create_sub_element(can_cluster_variants, 'CAN-CLUSTER-CONDITIONAL')
            physical_channels = create_sub_element(can_cluster_conditional, 'PHYSICAL-CHANNELS')
            physical_channel = create_sub_element(physical_channels, 'CAN-PHYSICAL-CHANNEL')
            create_sub_element(physical_channel, 'SHORT-NAME', 'CAN')
            frame_triggering = create_sub_element(physical_channel, 'FRAME-TRIGGERINGS')
        for frame in db.frames:
            can_frame_triggering = create_sub_element(frame_triggering, 'CAN-FRAME-TRIGGERING')
            create_sub_element(can_frame_triggering, 'SHORT-NAME', frame.name)
            frame_port_refs = create_sub_element(can_frame_triggering, 'FRAME-PORT-REFS')
            for transmitter in frame.transmitters:
                frame_port_ref = create_sub_element(frame_port_refs, 'FRAME-PORT-REF', dest='FRAME-PORT',
                                                    text="/ECU/{0}/CN_{0}/{1}".format(
                                                        transmitter, _frame_port_name(frame, "Tx")))
            for rec in frame.receivers:
                frame_port_ref = create_sub_element(frame_port_refs, 'FRAME-PORT-REF', dest='FRAME-PORT',
                                                    text="/ECU/{0}/CN_{0}/{1}".format(
                                                        rec, _frame_port_name(frame, "Rx")))
            frame_ref = create_sub_element(can_frame_triggering, 'FRAME-REF')
            triggering_targets = _frame_pdu_triggering_targets(
                frame, multiplex_plans.get(id(frame)), ar_version)
            if ar_version[0] == "3":
                frame_ref.set('DEST', 'FRAME')
                frame_ref.text = "/Frame/FRAME_{0}".format(frame.name)
                pdu_triggering_refs = create_sub_element(can_frame_triggering, 'I-PDU-TRIGGERING-REFS')
                for triggering_name, _, _ in triggering_targets:
                    create_sub_element(pdu_triggering_refs, 'I-PDU-TRIGGERING-REF',
                                       dest='I-PDU-TRIGGERING', text="/Cluster/CAN/{}".format(triggering_name))
            else:
                frame_ref.set('DEST', 'CAN-FRAME')
                frame_ref.text = "/CanFrame/FRAME_{0}".format(frame.name)
                pdu_triggering = create_sub_element(can_frame_triggering, 'PDU-TRIGGERINGS')
                for triggering_name, _, _ in triggering_targets:
                    pdu_triggering_ref_conditional = create_sub_element(
                        pdu_triggering, 'PDU-TRIGGERING-REF-CONDITIONAL')
                    create_sub_element(
                        pdu_triggering_ref_conditional, 'PDU-TRIGGERING-REF', dest='PDU-TRIGGERING',
                        text="/Cluster/CAN/{}".format(triggering_name))

            if frame.arbitration_id.extended is False:
                create_sub_element(can_frame_triggering, 'CAN-ADDRESSING-MODE', 'STANDARD')
            else:
                create_sub_element(can_frame_triggering, 'CAN-ADDRESSING-MODE', 'EXTENDED')

            if frame.is_fd:
                create_sub_element(can_frame_triggering, 'CAN-FRAME-RX-BEHAVIOR', "CAN-FD")
                create_sub_element(can_frame_triggering, 'CAN-FRAME-TX-BEHAVIOR', "CAN-FD")
            create_sub_element(can_frame_triggering, 'IDENTIFIER', str(frame.arbitration_id.id))

        if ar_version[0] == "3":
            ipdu_triggerings = create_sub_element(physical_channel, 'I-PDU-TRIGGERINGS')
            for frame in db.frames:
                for triggering_name, pdu_name, dest in _frame_pdu_triggering_targets(
                        frame, multiplex_plans.get(id(frame)), ar_version):
                    ipdu_triggering = create_sub_element(ipdu_triggerings, 'I-PDU-TRIGGERING')
                    create_sub_element(ipdu_triggering, 'SHORT-NAME', triggering_name)
                    create_sub_element(ipdu_triggering, 'I-PDU-REF', dest=dest,
                                       text="/PDU/{}".format(pdu_name))
            isignal_triggerings = create_sub_element(physical_channel, 'I-SIGNAL-TRIGGERINGS')
            for frame in db.frames:
                for signal in frame.signals:
                    isignal_triggering = create_sub_element(isignal_triggerings, 'I-SIGNAL-TRIGGERING')
                    create_sub_element(isignal_triggering, 'SHORT-NAME', _signal_triggering_name(signal_paths[id(signal)]))
                    isignal_port_refs = create_sub_element(isignal_triggering, 'I-SIGNAL-PORT-REFS')

                    for receiver in signal.receivers:
                        isignal_port_ref = create_sub_element(
                            isignal_port_refs,
                            'I-SIGNAL-PORT-REF',
                            '/ECU/{0}/CN_{0}/{1}'.format(receiver, _signal_port_name(signal_paths[id(signal)], "Rx")),
                            dest='SIGNAL-PORT')

                    isignal_ref = create_sub_element(
                        isignal_triggering, 'SIGNAL-REF', dest='I-SIGNAL', text="/ISignal/{}".format(signal_paths[id(signal)]))
        else:
            isignal_triggerings = create_sub_element(physical_channel, 'I-SIGNAL-TRIGGERINGS')
            for frame in db.frames:

                for signal in frame.signals:
                    isignal_triggering = create_sub_element(isignal_triggerings, 'I-SIGNAL-TRIGGERING')
                    create_sub_element(isignal_triggering, 'SHORT-NAME', _signal_triggering_name(signal_paths[id(signal)]))
                    isignal_port_refs = create_sub_element(isignal_triggering, 'I-SIGNAL-PORT-REFS')
                    for receiver in signal.receivers:
                        isignal_port_ref = create_sub_element(
                            isignal_port_refs,
                            'I-SIGNAL-PORT-REF',
                            '/ECU/{0}/CN_{0}/{1}'.format(receiver, _signal_port_name(signal_paths[id(signal)], "Rx")),
                            dest='I-SIGNAL-PORT')

                    isignal_ref = create_sub_element(isignal_triggering, 'I-SIGNAL-REF', dest='I-SIGNAL',
                                                     text="/ISignal/{0}".format(signal_paths[id(signal)]))
            ipdu_triggerings = create_sub_element(physical_channel, 'PDU-TRIGGERINGS')
            for frame in db.frames:
                for triggering_name, pdu_name, dest in _frame_pdu_triggering_targets(
                        frame, multiplex_plans.get(id(frame)), ar_version):
                    ipdu_triggering = create_sub_element(ipdu_triggerings, 'PDU-TRIGGERING')
                    create_sub_element(ipdu_triggering, 'SHORT-NAME', triggering_name)
                    # missing: I-PDU-PORT-REFS
                    create_sub_element(ipdu_triggering, 'I-PDU-REF', dest=dest,
                                       text="/PDU/{}".format(pdu_name))
                # missing: I-SIGNAL-TRIGGERINGS

                # TODO
                #        ipdu_triggerings = createSubElement(physical_channel, 'PDU-TRIGGERINGS')
                #        for frame in db.frames:
                #            ipdu_triggering = createSubElement(ipdu_triggerings, 'PDU-TRIGGERING')
                #            createSubElement(ipdu_triggering, 'SHORT-NAME', "PDUTRIGG_{0}".format(frame.name))
                #            ipdu_ref = createSubElement(ipdu_triggering, 'I-PDU-REF')
                #            ipdu_ref.set('DEST','SIGNAL-I-PDU')
                #            ipdu_ref.text = "/PDU/PDU_{0}".format(frame.name)

    #
    # AR-PACKAGE FRAME
    #
    ar_package = create_sub_element(top_level_packages, 'AR-PACKAGE')
    if ar_version[0] == "3":
        create_sub_element(ar_package, 'SHORT-NAME', 'Frame')
    else:
        create_sub_element(ar_package, 'SHORT-NAME', 'CanFrame')

    elements = create_sub_element(ar_package, 'ELEMENTS')
    for name in dbs:
        db = dbs[name]
        # TODO: reused frames will be paced multiple times in file
        for frame in db.frames:

            if ar_version[0] == "3":
                frame_ele = create_sub_element(elements, 'FRAME')
            else:
                frame_ele = create_sub_element(elements, 'CAN-FRAME')
            create_sub_element(frame_ele, 'SHORT-NAME', "FRAME_{0}".format(frame.name))
            if frame.comment:
                desc = create_sub_element(frame_ele, 'DESC')
                l2 = create_sub_element(desc, 'L-2')
                l2.set("L", "FOR-ALL")
                l2.text = frame.comment
            create_sub_element(frame_ele, 'FRAME-LENGTH', "%d" % frame.size)
            pdu_mappings = create_sub_element(frame_ele, 'PDU-TO-FRAME-MAPPINGS')
            plan = multiplex_plans.get(id(frame))
            if plan is None:
                mapping_targets = [("PDU_{0}".format(frame.name), 0,
                                    'SIGNAL-I-PDU' if ar_version[0] == "3" else 'I-SIGNAL-I-PDU')]
            else:
                mapping_targets = [
                    (top_level["name"], top_level["start"], _multiplex_pdu_dest(top_level, ar_version))
                    for top_level in plan["top_level"]
                ]
            for index, (pdu_name, start_position, dest) in enumerate(mapping_targets):
                pdu_mapping = create_sub_element(pdu_mappings, 'PDU-TO-FRAME-MAPPING')
                create_sub_element(
                    pdu_mapping, 'SHORT-NAME',
                    frame.name if len(mapping_targets) == 1 else "{}_{}".format(frame.name, index))
                create_sub_element(pdu_mapping, 'PACKING-BYTE-ORDER', "MOST-SIGNIFICANT-BYTE-LAST")
                create_sub_element(pdu_mapping, 'PDU-REF', text="/PDU/{}".format(pdu_name), dest=dest)
                create_sub_element(pdu_mapping, 'START-POSITION', str(start_position))

    #
    # AR-PACKAGE PDU
    #
    ar_package = create_sub_element(top_level_packages, 'AR-PACKAGE')
    create_sub_element(ar_package, 'SHORT-NAME', 'PDU')
    elements = create_sub_element(ar_package, 'ELEMENTS')
    for name in dbs:
        db = dbs[name]
        for frame in db.frames:
            plan = multiplex_plans.get(id(frame))
            if plan is not None:
                _write_multiplex_frame_pdus(elements, frame, plan, signal_paths, ar_version)
                continue

            if ar_version[0] == "3":
                signal_ipdu = create_sub_element(elements, 'SIGNAL-I-PDU')
                create_sub_element(signal_ipdu, 'SHORT-NAME', "PDU_{}".format(frame.name))
                create_sub_element(signal_ipdu, 'LENGTH', str(frame.size * 8))
            else:
                signal_ipdu = create_sub_element(elements, 'I-SIGNAL-I-PDU')
                create_sub_element(signal_ipdu, 'SHORT-NAME', "PDU_{}".format(frame.name))
                create_sub_element(signal_ipdu, 'LENGTH', str(frame.size))

            if frame.effective_cycle_time:
                _create_cyclic_timing(signal_ipdu, frame.effective_cycle_time, ar_version)

            if ar_version[0] == "3":
                signal_to_pdu_mappings = create_sub_element(signal_ipdu, 'SIGNAL-TO-PDU-MAPPINGS')
            else:
                signal_to_pdu_mappings = create_sub_element(signal_ipdu, 'I-SIGNAL-TO-PDU-MAPPINGS')

            for signal in frame.signals:
                _create_signal_to_pdu_mapping(
                    signal_to_pdu_mappings, signal, signal_paths, ar_version)
                # missing: TRANSFER-PROPERTY: PENDING/...

            for group in frame.signalGroups:
                signal_to_pdu_mapping = create_sub_element(signal_to_pdu_mappings, 'I-SIGNAL-TO-I-PDU-MAPPING')
                create_sub_element(signal_to_pdu_mapping, 'SHORT-NAME', group.name)
                signal_ref = create_sub_element(signal_to_pdu_mapping, 'SIGNAL-REF',
                                                text="/ISignal/{}".format(signal_paths[id(group)]), dest='I-SIGNAL')
                # TODO: TRANSFER-PROPERTY: PENDING???

    #
    # AR-PACKAGE ISignal
    #
    ar_package = create_sub_element(top_level_packages, 'AR-PACKAGE')
    create_sub_element(ar_package, 'SHORT-NAME', 'ISignal')
    elements = create_sub_element(ar_package, 'ELEMENTS')
    for name in dbs:
        db = dbs[name]
        for frame in db.frames:

            for signal in frame.signals:
                elements = get_elements_for_path(ar_package, signal_paths[id(signal)])
                if element_exists(elements, 'I-SIGNAL', signal.name):
                    continue

                signal_ele = create_sub_element(elements, 'I-SIGNAL')
                create_sub_element(signal_ele, 'SHORT-NAME', signal.name)
                if ar_version[0] == "4":
                    start_value = _raw_start_value(signal)
                    if start_value is not None:
                        init_value = create_sub_element(signal_ele, 'INIT-VALUE')
                        value_specification = create_sub_element(init_value, 'NUMERICAL-VALUE-SPECIFICATION')
                        create_sub_element(value_specification, 'VALUE', str(start_value))
                    create_sub_element(signal_ele, 'LENGTH', str(signal.size))

                    network_represent_props = create_sub_element(
                        signal_ele, 'NETWORK-REPRESENTATION-PROPS')
                    sw_data_def_props_variants = create_sub_element(
                        network_represent_props, 'SW-DATA-DEF-PROPS-VARIANTS')
                    sw_data_def_props_conditional = create_sub_element(
                        sw_data_def_props_variants, 'SW-DATA-DEF-PROPS-CONDITIONAL')

                    base_type_ref = create_sub_element(sw_data_def_props_conditional, 'BASE-TYPE-REF')
                    base_type_ref.set('DEST', 'SW-BASE-TYPE')
                    create_type, size = get_base_type_of_signal(signal)
                    base_type_ref.text = "/DataType/{}".format(create_type)
                    compu_method_ref = create_sub_element(
                        sw_data_def_props_conditional,
                        'COMPU-METHOD-REF',
                        '/DataType/Semantics/{}'.format(signal_paths[id(signal)]))
                    compu_method_ref.set('DEST', 'COMPU-METHOD')
                    unit_ref = create_sub_element(
                        sw_data_def_props_conditional,
                        'UNIT-REF',
                        '/DataType/Unit/{}'.format(signal_paths[id(signal)]), dest='UNIT')

                sys_sig_ref = create_sub_element(signal_ele, 'SYSTEM-SIGNAL-REF')
                sys_sig_ref.text = "/Signal/{}".format(signal_paths[id(signal)])

                sys_sig_ref.set('DEST', 'SYSTEM-SIGNAL')
            for group in frame.signalGroups:
                elements = get_elements_for_path(ar_package, signal_paths[id(group)])
                signal_ele = create_sub_element(elements, 'I-SIGNAL')
                create_sub_element(signal_ele, 'SHORT-NAME', group.name)
                # arxml: reference the SYSTEM-SIGNAL-GROUP by its system name (#777)
                sys_path = signal_paths[id(group)][:-len(group.name)] + (group.sys_name if group.sys_name else group.name)
                sys_sig_ref = create_sub_element(signal_ele, 'SYSTEM-SIGNAL-REF', text="/Signal/{}".format(sys_path),
                                                 dest='SYSTEM-SIGNAL-GROUP')

    #
    # AR-PACKAGE Constants: start values of the signals in AUTOSAR 3
    #
    if ar_version[0] == "3":
        constants_package = create_sub_element(top_level_packages, 'AR-PACKAGE')
        create_sub_element(constants_package, 'SHORT-NAME', 'Constants')
        create_sub_element(constants_package, 'ELEMENTS')

    #
    # AR-PACKAGE Signal
    #
    ar_package = create_sub_element(top_level_packages, 'AR-PACKAGE')
    create_sub_element(ar_package, 'SHORT-NAME', 'Signal')
    elements = create_sub_element(ar_package, 'ELEMENTS')
    for name in dbs:
        db = dbs[name]
        for frame in db.frames:

            for signal in frame.signals:
                elements = get_elements_for_path(ar_package, signal_paths[id(signal)])
                if element_exists(elements, 'SYSTEM-SIGNAL', signal.name):
                    continue

                signal_ele = create_sub_element(elements, 'SYSTEM-SIGNAL')
                create_sub_element(signal_ele, 'SHORT-NAME', signal.name)
                if signal.comment:
                    desc = create_sub_element(signal_ele, 'DESC')
                    l2 = create_sub_element(desc, 'L-2')
                    l2.set("L", "FOR-ALL")
                    l2.text = signal.comment
                if ar_version[0] == "3":
                    data_type_ref = create_sub_element(signal_ele, 'DATA-TYPE-REF',
                                                       text="/DataType/{}".format(signal_paths[id(signal)]))
                    if signal.is_float:
                        data_type_ref.set('DEST', 'REAL-TYPE')
                        literal_type = 'REAL-LITERAL'
                    else:
                        data_type_ref.set('DEST', 'INTEGER-TYPE')
                        literal_type = 'INTEGER-LITERAL'
                    start_value = _raw_start_value(signal)
                    if start_value is not None:
                        create_sub_element(signal_ele, 'INIT-VALUE-REF', dest=literal_type,
                                           text="/Constants/{}/{}".format(signal_paths[id(signal)], signal.name))
                        constant = create_sub_element(
                            get_elements_for_path(constants_package, signal_paths[id(signal)]), 'CONSTANT-SPECIFICATION')
                        create_sub_element(constant, 'SHORT-NAME', signal.name)
                        literal = create_sub_element(create_sub_element(constant, 'VALUE'), literal_type)
                        create_sub_element(literal, 'SHORT-NAME', signal.name)
                        create_sub_element(literal, 'TYPE-TREF', data_type_ref.text, dest=data_type_ref.get('DEST'))
                        create_sub_element(literal, 'VALUE', str(start_value))
                    create_sub_element(signal_ele, 'LENGTH', str(signal.size))
                elif _declared_limits(signal) is not None:
                    create_sub_element(signal_ele, 'DATA-CONSTR-REF', dest='DATA-CONSTR',
                                       text="/DataType/DataConstr/{}".format(signal_paths[id(signal)]))
            for group in frame.signalGroups:
                elements = get_elements_for_path(ar_package, signal_paths[id(group)])
                group_ele = create_sub_element(elements, 'SYSTEM-SIGNAL-GROUP')
                create_sub_element(group_ele, 'SHORT-NAME', group.sys_name if group.sys_name else group.name)
                if ar_version[0] == "3":
                    data_type_ref.set('DEST', 'INTEGER-TYPE')  # todo check this
                sys_signal_refs = create_sub_element(
                    group_ele, 'SYSTEM-SIGNAL-REFS')
                for member in group.signals:
                    member_ele = create_sub_element(
                        sys_signal_refs, 'SYSTEM-SIGNAL-REF', dest='SYSTEM-SIGNAL',
                        text="/Signal/{}".format(signal_paths.get(id(member), member.name)))

    #
    # AR-PACKAGE Datatype
    #
    ar_package = create_sub_element(top_level_packages, 'AR-PACKAGE')
    create_sub_element(ar_package, 'SHORT-NAME', 'DataType')
    elements = create_sub_element(ar_package, 'ELEMENTS')

    if ar_version[0] == "3":
        for name in dbs:
            db = dbs[name]
            for frame in db.frames:

                for signal in frame.signals:
                    elements = get_elements_for_path(ar_package, signal_paths[id(signal)])
                    if signal.is_float:
                        type_ele = create_sub_element(elements, 'REAL-TYPE')
                    else:
                        type_ele = create_sub_element(elements, 'INTEGER-TYPE')
                    create_sub_element(type_ele, 'SHORT-NAME', signal.name)
                    sw_data_def_props = create_sub_element(
                        type_ele, 'SW-DATA-DEF-PROPS')
                    if signal.is_float:
                        encoding = create_sub_element(type_ele, 'ENCODING')
                        if signal.size > 32:
                            encoding.text = "DOUBLE"
                        else:
                            encoding.text = "SINGLE"
                    base_type = add_base_type(get_elements_for_path(ar_package, "BaseTypes/"), signal)
                    create_sub_element(sw_data_def_props, 'BASE-TYPE-REF', dest='SW-BASE-TYPE',
                                       text="/DataType/BaseTypes/{}".format(base_type))
                    compu_method_ref = create_sub_element(sw_data_def_props, 'COMPU-METHOD-REF', dest='COMPU-METHOD',
                                                          text="/DataType/Semantics/{}".format(signal_paths[id(signal)]))
    else:
        for name in dbs:
            db = dbs[name]
            for frame in db.frames:

                for signal in frame.signals:
                    add_base_type(elements, signal)

    subpackages = get_sub_packages(ar_package)
    ar_package = create_sub_element(subpackages, 'AR-PACKAGE')
    create_sub_element(ar_package, 'SHORT-NAME', 'Semantics')
    elements = create_sub_element(ar_package, 'ELEMENTS')
    for name in dbs:
        db = dbs[name]
        for frame in db.frames:

            for signal in frame.signals:
                elements = get_elements_for_path(ar_package, signal_paths[id(signal)])
                if element_exists(elements, 'COMPU-METHOD', signal.name):
                    continue

                compu_method = create_sub_element(elements, 'COMPU-METHOD')
                create_sub_element(compu_method, 'SHORT-NAME', signal.name)
                create_sub_element(
                    compu_method, 'CATEGORY', 'SCALE_LINEAR_AND_TEXTTABLE' if signal.values else 'SCALE_LINEAR')
                create_sub_element(compu_method, 'UNIT-REF', text="/DataType/Unit/{}".format(signal_paths[id(signal)]), dest='UNIT')
                compu_int_to_phys = create_sub_element(
                    compu_method, 'COMPU-INTERNAL-TO-PHYS')
                compu_scales = create_sub_element(compu_int_to_phys, 'COMPU-SCALES')
                compu_scale = create_sub_element(compu_scales, 'COMPU-SCALE')
                create_sub_element(compu_scale, 'SHORT-LABEL', 'Linear_scale')
                # a negative factor maps the minimum to the highest raw value
                lower, upper = sorted(signal.phys2raw(limit) for limit in (signal.min, signal.max))
                create_sub_element(compu_scale, 'LOWER-LIMIT', str(lower))
                create_sub_element(compu_scale, 'UPPER-LIMIT', str(upper))
                compu_rationsl_coeff = create_sub_element(compu_scale, 'COMPU-RATIONAL-COEFFS')
                compu_numerator = create_sub_element(compu_rationsl_coeff, 'COMPU-NUMERATOR')
                create_sub_element(compu_numerator, 'V', _format_scaling(signal.offset))
                create_sub_element(compu_numerator, 'V', _format_scaling(signal.factor))
                compu_denomiator = create_sub_element(compu_rationsl_coeff, 'COMPU-DENOMINATOR')
                create_sub_element(compu_denomiator, 'V', "1")
                for i, value in enumerate(sorted(signal.values)):
                    compu_scale = create_sub_element(compu_scales, 'COMPU-SCALE')
                    desc = create_sub_element(compu_scale, 'DESC')
                    l2 = create_sub_element(desc, 'L-2')
                    l2.set('L', 'FOR-ALL')
                    l2.text = signal.values[value]
                    create_sub_element(compu_scale, 'LOWER-LIMIT', str(value))
                    create_sub_element(compu_scale, 'UPPER-LIMIT', str(value))
                    compu_const = create_sub_element(compu_scale, 'COMPU-CONST')
                    create_sub_element(compu_const, 'VT', 'cm_' + str(i) + '_'
                        + re.sub(r'[^\w]', '', signal.values[value].replace(' ', '_')))

    ar_package = create_sub_element(subpackages, 'AR-PACKAGE')
    create_sub_element(ar_package, 'SHORT-NAME', 'Unit')
    elements = create_sub_element(ar_package, 'ELEMENTS')
    for name in dbs:
        db = dbs[name]
        for frame in db.frames:

            for signal in frame.signals:
                elements = get_elements_for_path(ar_package, signal_paths[id(signal)])
                if element_exists(elements, 'UNIT', signal.name):
                    continue

                unit = create_sub_element(elements, 'UNIT')
                create_sub_element(unit, 'SHORT-NAME', signal.name)
                create_sub_element(unit, 'DISPLAY-NAME', signal.unit)

    if ar_version[0] != "3":
        #
        # AR-PACKAGE DataConstr
        #
        # The loader reads min/max from INTERNAL-CONSTRS inside DATA-CONSTR-RULE (#797).
        # Only signals that narrow their raw range get a constraint, and the package is
        # only created when one does, so files without a constraint are written as before.
        ar_package = None
        elements = None
        for name in dbs:
            db = dbs[name]
            for frame in db.frames:

                for signal in frame.signals:
                    limits = _declared_limits(signal)
                    if limits is None:
                        continue
                    if ar_package is None:
                        ar_package = create_sub_element(subpackages, 'AR-PACKAGE')
                        create_sub_element(ar_package, 'SHORT-NAME', 'DataConstr')
                        elements = create_sub_element(ar_package, 'ELEMENTS')
                    elements = get_elements_for_path(ar_package, signal_paths[id(signal)])
                    if element_exists(elements, 'DATA-CONSTR', signal.name):
                        continue

                    data_constr = create_sub_element(elements, 'DATA-CONSTR')
                    create_sub_element(data_constr, 'SHORT-NAME', signal.name)
                    rule = create_sub_element(data_constr, 'DATA-CONSTR-RULE')
                    constrs = create_sub_element(rule, 'INTERNAL-CONSTRS')
                    lower, upper = sorted(signal.phys2raw(limit) for limit in limits)
                    create_sub_element(constrs, 'LOWER-LIMIT', str(lower))
                    create_sub_element(constrs, 'UPPER-LIMIT', str(upper))

    tx_ipdu_groups = {}  # type: typing.Dict[str, typing.List[Frame]]
    rx_ipdu_groups = {}  # type: typing.Dict[str, typing.List[Frame]]

    #
    # AR-PACKAGE ECU
    #
    ar_package = create_sub_element(top_level_packages, 'AR-PACKAGE')
    create_sub_element(ar_package, 'SHORT-NAME', 'ECU')
    elements = create_sub_element(ar_package, 'ELEMENTS')
    for name in dbs:
        db = dbs[name]
        for ecu in db.ecus:
            ecu_instance = create_sub_element(elements, 'ECU-INSTANCE')
            create_sub_element(ecu_instance, 'SHORT-NAME', ecu.name)
            if ecu.comment:
                desc = create_sub_element(ecu_instance, 'DESC')
                l2 = create_sub_element(desc, 'L-2')
                l2.set('L', 'FOR-ALL')
                l2.text = ecu.comment

            if ar_version[0] == "3":
                asso_ipdu_group_refs = create_sub_element(
                    ecu_instance, 'ASSOCIATED-I-PDU-GROUP-REFS')
                connectors = create_sub_element(ecu_instance, 'CONNECTORS')
                comm_connector = create_sub_element(connectors, 'COMMUNICATION-CONNECTOR')
            else:
                asso_ipdu_group_refs = create_sub_element(ecu_instance, 'ASSOCIATED-COM-I-PDU-GROUP-REFS')
                connectors = create_sub_element(ecu_instance, 'CONNECTORS')
                comm_connector = create_sub_element(connectors, 'CAN-COMMUNICATION-CONNECTOR')

            create_sub_element(comm_connector, 'SHORT-NAME', 'CN_' + ecu.name)
            ecu_comm_port_instances = create_sub_element(comm_connector, 'ECU-COMM-PORT-INSTANCES')

            rec_temp = None
            send_temp = None

            for frame in db.frames:

                if ecu.name in frame.transmitters:
                    frame_port = create_sub_element(ecu_comm_port_instances, 'FRAME-PORT')
                    create_sub_element(frame_port, 'SHORT-NAME', _frame_port_name(frame, "Tx"))
                    create_sub_element(frame_port, 'COMMUNICATION-DIRECTION', 'OUT')
                    send_temp = 1
                    if ecu.name + "_Tx" not in tx_ipdu_groups:
                        tx_ipdu_groups[ecu.name + "_Tx"] = []
                    tx_ipdu_groups[ecu.name + "_Tx"].append(frame)

                    # missing I-PDU-PORT
                    for signal in frame.signals:
                        if ar_version[0] == "3":
                            signal_port = create_sub_element(ecu_comm_port_instances, 'SIGNAL-PORT')
                        else:
                            signal_port = create_sub_element(ecu_comm_port_instances, 'I-SIGNAL-PORT')

                        create_sub_element(signal_port, 'SHORT-NAME', _signal_port_name(signal_paths[id(signal)], "Tx"))
                        create_sub_element(signal_port, 'COMMUNICATION-DIRECTION', 'OUT')
                if ecu.name in frame.receivers:
                    frame_port = create_sub_element(ecu_comm_port_instances, 'FRAME-PORT')
                    create_sub_element(frame_port, 'SHORT-NAME', _frame_port_name(frame, "Rx"))
                    create_sub_element(frame_port, 'COMMUNICATION-DIRECTION', 'IN')
                    rec_temp = 1
                    if ecu.name + "_Rx" not in rx_ipdu_groups:
                        rx_ipdu_groups[ecu.name + "_Rx"] = []
                    rx_ipdu_groups[ecu.name + "_Rx"].append(frame)

                    # missing I-PDU-PORT
                    for signal in frame.signals:
                        if ecu.name in signal.receivers:
                            if ar_version[0] == "3":
                                signal_port = create_sub_element(ecu_comm_port_instances, 'SIGNAL-PORT')
                            else:
                                signal_port = create_sub_element(ecu_comm_port_instances, 'I-SIGNAL-PORT')

                            create_sub_element(signal_port, 'SHORT-NAME', _signal_port_name(signal_paths[id(signal)], "Rx"))
                            create_sub_element(signal_port, 'COMMUNICATION-DIRECTION', 'IN')

            if rec_temp is not None:
                if ar_version[0] == "3":
                    asso_ipdu_group_ref = create_sub_element(asso_ipdu_group_refs, 'ASSOCIATED-I-PDU-GROUP-REF',
                                                             dest="I-PDU-GROUP")
                else:
                    asso_ipdu_group_ref = create_sub_element(asso_ipdu_group_refs, 'ASSOCIATED-COM-I-PDU-GROUP-REF',
                                                             dest="I-SIGNAL-I-PDU-GROUP")

                asso_ipdu_group_ref.text = "/IPDUGroup/{0}_Rx".format(ecu.name)

            if send_temp is not None:
                if ar_version[0] == "3":
                    asso_ipdu_group_ref = create_sub_element(asso_ipdu_group_refs, 'ASSOCIATED-I-PDU-GROUP-REF',
                                                             dest="I-PDU-GROUP")
                else:
                    asso_ipdu_group_ref = create_sub_element(asso_ipdu_group_refs, 'ASSOCIATED-COM-I-PDU-GROUP-REF',
                                                             dest="I-SIGNAL-I-PDU-GROUP")
                asso_ipdu_group_ref.text = "/IPDUGroup/{}_Tx".format(ecu.name)

    #
    # AR-PACKAGE IPDUGroup
    #
    ar_package = create_sub_element(top_level_packages, 'AR-PACKAGE')
    create_sub_element(ar_package, 'SHORT-NAME', 'IPDUGroup')
    elements = create_sub_element(ar_package, 'ELEMENTS')
    for pdu_group in tx_ipdu_groups:
        if ar_version[0] == "3":
            ipdu_grp = create_sub_element(elements, 'I-PDU-GROUP')
        else:
            ipdu_grp = create_sub_element(elements, 'I-SIGNAL-I-PDU-GROUP')

        create_sub_element(ipdu_grp, 'SHORT-NAME', pdu_group)
        create_sub_element(ipdu_grp, 'COMMUNICATION-DIRECTION', "OUT")

        if ar_version[0] == "3":
            ipdu_refs = create_sub_element(ipdu_grp, 'I-PDU-REFS')
            for frame in tx_ipdu_groups[pdu_group]:
                for _, pdu_name, dest in _frame_pdu_triggering_targets(
                        frame, multiplex_plans.get(id(frame)), ar_version):
                    create_sub_element(ipdu_refs, 'I-PDU-REF', dest=dest, text="/PDU/{}".format(pdu_name))
        else:
            isignal_ipdus = create_sub_element(ipdu_grp, 'I-SIGNAL-I-PDUS')
            for frame in tx_ipdu_groups[pdu_group]:
                for _, pdu_name, dest in _frame_pdu_triggering_targets(
                        frame, multiplex_plans.get(id(frame)), ar_version):
                    isignal_ipdu_ref_conditional = create_sub_element(
                        isignal_ipdus, 'I-SIGNAL-I-PDU-REF-CONDITIONAL')
                    create_sub_element(
                        isignal_ipdu_ref_conditional, 'I-SIGNAL-I-PDU-REF', dest=dest,
                        text="/PDU/{}".format(pdu_name))

    if ar_version[0] == "3":
        for pdu_group in rx_ipdu_groups:
            ipdu_grp = create_sub_element(elements, 'I-PDU-GROUP')
            create_sub_element(ipdu_grp, 'SHORT-NAME', pdu_group)
            create_sub_element(ipdu_grp, 'COMMUNICATION-DIRECTION', "IN")

            ipdu_refs = create_sub_element(ipdu_grp, 'I-PDU-REFS')
            for frame in rx_ipdu_groups[pdu_group]:
                for _, pdu_name, dest in _frame_pdu_triggering_targets(
                        frame, multiplex_plans.get(id(frame)), ar_version):
                    create_sub_element(ipdu_refs, 'I-PDU-REF', dest=dest, text="/PDU/{}".format(pdu_name))
    else:
        for pdu_group in rx_ipdu_groups:
            ipdu_grp = create_sub_element(elements, 'I-SIGNAL-I-PDU-GROUP')
            create_sub_element(ipdu_grp, 'SHORT-NAME', pdu_group)
            create_sub_element(ipdu_grp, 'COMMUNICATION-DIRECTION', "IN")
            isignal_ipdus = create_sub_element(ipdu_grp, 'I-SIGNAL-I-PDUS')
            for frame in rx_ipdu_groups[pdu_group]:
                for _, pdu_name, dest in _frame_pdu_triggering_targets(
                        frame, multiplex_plans.get(id(frame)), ar_version):
                    isignal_ipdu_ref_conditional = create_sub_element(
                        isignal_ipdus, 'I-SIGNAL-I-PDU-REF-CONDITIONAL')
                    create_sub_element(
                        isignal_ipdu_ref_conditional, 'I-SIGNAL-I-PDU-REF', dest=dest,
                        text="/PDU/{}".format(pdu_name))

    f.write(lxml.etree.tostring(root, pretty_print=True, xml_declaration=True))


###################################
# read ARXML
###################################


frames_cache = {}  # type: typing.Dict[_Element, Frame]


def get_signalgrp_and_signals(sys_signal, sys_signal_array, frame, group_id, ea):
    # type: (_Element, typing.Sequence[_Element], typing.Union[Frame, Pdu], int, Earxml) -> None
    members = [ea.get_element_name(signal) for signal in sys_signal_array]

    # get data related to E2E-Protection
    transformer_ele = ea.follow_ref(sys_signal, "TRANSFORMER-REF")
    e2e_properties = None
    if transformer_ele is not None:
        _tmp_ele = ea.get_child(transformer_ele, "PROFILE-NAME")
        e2e_profile = _tmp_ele.text if _tmp_ele is not None else None
        _tmp_ele = ea.get_child(transformer_ele, "DATA-ID-MODE")
        e2e_data_id_mode = _tmp_ele.text if _tmp_ele is not None else None

        trans_isignal_propss_elem = ea.get_child(sys_signal, "TRANSFORMATION-I-SIGNAL-PROPSS")

        _tmp_ele = ea.get_children(trans_isignal_propss_elem, "DATA-ID")
        if _tmp_ele is not None:
            e2e_data_ids = [_parse_integer(x.text) for x in _tmp_ele]

        _tmp_ele = ea.get_child(trans_isignal_propss_elem, "DATA-LENGTH")
        e2e_data_length = _parse_integer(_tmp_ele.text) if _tmp_ele is not None else None

        e2e_properties = AutosarE2EProperties(e2e_profile, e2e_data_id_mode, e2e_data_ids, e2e_data_length)

    # arxml: system name = SHORT-NAME of the referenced SYSTEM-SIGNAL-GROUP (#777)
    sys_signal_group = ea.follow_ref(sys_signal, "SYSTEM-SIGNAL-GROUP-REF")
    sys_name = ea.get_element_name(sys_signal_group) if sys_signal_group is not None else None

    frame.add_signal_group(ea.get_element_name(sys_signal), group_id, members, e2e_properties, sys_name)


def decode_compu_method(compu_method, ea, float_factory, value_ranges=None):
    # type: (_Element, Earxml, _FloatFactory, typing.Optional[list]) -> typing.Tuple
    values = {}  # type: typing.Dict[typing.Any, typing.Any]
    factor = float_factory(1.0)
    offset = float_factory(0)

    if compu_method is None:
        return values, factor, offset, None, None

    unit = ea.follow_ref(compu_method, "UNIT-REF")
    const = None
    compu_scales = ea.find_children_by_path(compu_method, "COMPU-INTERNAL-TO-PHYS/COMPU-SCALES/COMPU-SCALE")
    for compu_scale in compu_scales:
        ll = ea.get_child(compu_scale, "LOWER-LIMIT")
        ul = ea.get_child(compu_scale, "UPPER-LIMIT")
        sl = ea.get_child(compu_scale, "SHORT-LABEL")
        if sl is None:
            desc = ea.get_element_desc(compu_scale)
        else:
            desc = sl.text
        #####################################################################################################
        # Modification to support sourcing the COMPU_METHOD info from the Vector NETWORK-REPRESENTATION-PROPS
        # keyword definition. 06Jun16
        #####################################################################################################

        if desc is None or len(desc) == 0:
            vt = ea.get_sub_by_name(compu_scale, 'VT')
            if vt is not None:
                desc = vt.text

        rational = ea.get_child(compu_scale, "COMPU-RATIONAL-COEFFS")

        if rational is None and ll is not None and ul is not None and desc is not None and \
            canmatrix.utils.decode_number(ul.text,float_factory) == canmatrix.utils.decode_number(ll.text, float_factory):
            #####################################################################################################
            #####################################################################################################
            values[ll.text] = desc
        elif rational is None and ll is not None and ul is not None and desc is not None \
                and value_ranges is not None:
            # value-to-text rule with a range instead of a single value - no single value table
            # entry possible, keep it as scale range (#667)
            value_ranges.append({
                "min": canmatrix.utils.decode_number(ll.text, float_factory),
                "max": canmatrix.utils.decode_number(ul.text, float_factory),
                "label": desc})

        # scale_desc = ea.get_element_desc(compu_scale)
        if rational is not None:
            numerator_parent = ea.get_child(rational, "COMPU-NUMERATOR")
            numerator_vs = ea.get_children(numerator_parent, "V") if numerator_parent is not None else []
            numerator_vs = [v for v in numerator_vs if v.text]  # some tools write an empty element for a missing value

            denominator_parent = ea.get_child(rational, "COMPU-DENOMINATOR")
            denominator_vs = ea.get_children(denominator_parent, "V") if denominator_parent is not None else []
            denominator_vs = [v for v in denominator_vs if v.text]

            try:
                # Parse coefficients
                num = [float_factory(v.text) for v in numerator_vs]

                # AUTOSAR: missing denominator usually implies 1
                if denominator_vs:
                    den = [float_factory(v.text) for v in denominator_vs]
                else:
                    den = [float_factory(1)]

                d0 = den[0] if den else float_factory(1)

                if d0 == 0:
                    raise decimal.DivisionByZero

                # Detect polynomial (more than linear)
                if len(num) > 2 or len(den) > 1:
                    logger.warning(
                        "ARXML signal scaling: polynomial scaling not fully supported, "
                        "replacing by factor=1 and offset=0. "
                        "numerator=%r denominator=%r",
                        num, den,
                    )
                    factor = float_factory(1)
                    offset = float_factory(0)
                else:
                    # Linear / affine cases
                    if len(num) >= 2:
                        # phys = (num0 + num1 * raw) / d0
                        offset = num[0] / d0
                        factor = num[1] / d0
                    elif len(num) == 1:
                        # Only offset or constant mapping: phys = num0 / d0
                        offset = num[0] / d0
                        factor = float_factory(0)
                    else:
                        # No coefficients — keep default 1/0 and warn
                        logger.warning(
                            "ARXML signal scaling: COMPU-RATIONAL-COEFFS without coefficients. "
                            "Using factor=1 and offset=0."
                        )
                        factor = float_factory(1)
                        offset = float_factory(0)

            except (decimal.DivisionByZero, decimal.InvalidOperation, IndexError) as e:
                logger.warning(
                    "ARXML signal scaling: invalid rational coefficients (%s). "
                    "Replacing with factor=1 and offset=0. numerator=%r denominator=%r",
                    e, [v.text for v in numerator_vs], [v.text for v in denominator_vs],
                )
                factor = float_factory(1)
                offset = float_factory(0)
        else:
            const = ea.get_child(compu_scale, "COMPU-CONST")
            # add value
            if const is None:
                logger.warning("Unknown Compu-Method: at sourceline %d ", compu_method.sourceline)
    return values, factor, offset, unit, const


def eval_type_of_signal(type_encoding, base_type, ea):
    if type_encoding == "NONE":
        is_signed = False
        is_float = False
    elif type_encoding == "2C":
        is_signed = True
        is_float = False
    elif type_encoding == "IEEE754" or type_encoding == "SINGLE" or type_encoding == "DOUBLE":
        is_signed = True
        is_float = True
    elif type_encoding == "BOOLEAN":
        is_signed = False
        is_float = False
    elif base_type is not None:
        is_float = False
        if isinstance(base_type, _LxmlElement):
            type_name = ea.get_element_name(base_type)
        else:
            type_name = base_type
        if type_name[0] == 'u':
            is_signed = False  # unsigned
        else:
            is_signed = True  # signed
    else:
        is_float = False
        is_signed = False  # signed
    return is_signed, is_float


def ar_byteorder_is_little(in_string):
    if in_string == 'MOST-SIGNIFICANT-BYTE-LAST' or in_string == 'OPAQUE':
        return True
    return False


def get_signals(signal_array, frame, ea, multiplex_id, float_factory, bit_offset=0,
                generated_update_bits_init_to_1=False):
    # type: (typing.Sequence[_Element], typing.Union[Frame, Pdu], Earxml, typing.Optional[int], typing.Callable, int, bool) -> typing.List[Signal]
    """Add signals from xml to the Frame.
    ATTENTION: be careful if you plan to use bit_offset != 0.
               This will result in non-valid signal definitions (start-bit) in relation to the PDU.
               Maybe a possible refactoring in the future to remove this bit_offset if no further need is identified?"""

    group_id = 1
    imported_signals = []
    if signal_array is None:  # Empty signalarray - nothing to do
        return imported_signals
    for signal in signal_array:
        compu_method = None
        motorola = ea.get_child(signal, "PACKING-BYTE-ORDER")
        start_bit = ea.get_child(signal, "START-POSITION")

        # To Get Update Bit
        ub_start_bit = ea.get_child(signal, "UPDATE-INDICATION-BIT-POSITION")

        isignal = ea.follow_ref(signal, "SIGNAL-REF")
        if isignal is None:
            isignal = ea.follow_ref(signal, "I-SIGNAL-REF")  # AR4

        if isignal is None:
            isignal = ea.follow_ref(signal, "I-SIGNAL-GROUP-REF")
            if isignal is not None:
                logger.debug("get_signals: found I-SIGNAL-GROUP")
                isignal_array = ea.follow_all_ref(isignal, "I-SIGNAL-REF")
                get_signalgrp_and_signals(isignal, isignal_array, frame, group_id, ea)
                if ub_start_bit is not None:
                    _ub_target_signal_name = ea.get_element_name(isignal)
                    ub_name = _ub_target_signal_name + "_UB"
                    _init_value = 1 if generated_update_bits_init_to_1 else 0
                    isignal_ub = Signal(ub_name,
                                                  comment=f"Update-Bit for Signal '{_ub_target_signal_name}'",
                                                  start_bit=_parse_integer(ub_start_bit.text),
                                                  size = 1,
                                                  is_signed = False,
                                                  unit = "Unitless",
                                                  initial_value=_init_value)
                    frame.add_signal(isignal_ub)

                group_id = group_id + 1
                continue
        if isignal is None:
            logger.debug(
                'Frame %s, no isignal for %s found',
                frame.name, ea.get_element_name(signal))

        receiver = []  # type: typing.List[str]

        for triggering in ea.selector(isignal, "<<I-SIGNAL-TRIGGERING"):
            try:
                reciving_ecu_instances = ea.selector(triggering, ">>I-SIGNAL-PORT-REF//COMMUNICATION-DIRECTION:IN/../../..")
                receiver = [ea.get_short_name(a) for a in reciving_ecu_instances]
            except IndexError:
                pass

        base_type_name = None
        type_encoding = None
        base_type = ea.follow_ref(isignal, "BASE-TYPE-REF")  # AR4
        if base_type is None:
            a = ea.selector(isignal, ">SYSTEM-SIGNAL-REF>DATA-TYPE-REF>BASE-TYPE-REF")
            if len(a) > 0:
                base_type = a[0]
        try:
            if base_type is None:
                # if not found, get/check if it's an autosar defined SwBaseType
                # search in different locations
                _search_for_base_type = [ea.get_child(isignal, "BASE-TYPE-REF")]
                _tmp = ea.selector(isignal, ">SYSTEM-SIGNAL-REF>DATA-TYPE-REF>BASE-TYPE-REF")
                if _tmp is not None:
                    _search_for_base_type.extend(_tmp)
                _tmp = ea.selector(isignal, ">SYSTEM-SIGNAL-REF>BASE-TYPE-REF")
                if _tmp is not None:
                    _search_for_base_type.extend(_tmp)
                for _ele in _search_for_base_type:
                    if _ele is None:
                        continue
                    type_encoding = AutosarBasePlatformTypes.encoding_by_ref(_ele)
                    base_type_name = AutosarBasePlatformTypes.datatype_by_ref(_ele)
                    if type_encoding is not None:
                        break
                # If type_encoding still None after loop, set default
                if type_encoding is None:
                    type_encoding = "NONE"
            else:
                # a missing BASE-TYPE-ENCODING dereferences None here; that is
                # caught by the except AttributeError below and defaults to "NONE"
                type_encoding = typing.cast(typing.Any, ea.get_child(base_type, "BASE-TYPE-ENCODING")).text
                base_type_name = ea.get_element_name(base_type)
        except AttributeError:
            type_encoding = "NONE"
        signal_name = None  # type: typing.Optional[str]
        signal_name_elem = ea.get_child(isignal, "LONG-NAME")
        if signal_name_elem is not None:
            signal_name_elem = ea.get_child(signal_name_elem, "L-4")
            if signal_name_elem is not None:
                signal_name = signal_name_elem.text

        system_signal = ea.follow_ref(isignal, "SYSTEM-SIGNAL-REF")

        if system_signal is None:
            logger.debug('Frame %s, signal %s has no system-signal', frame.name, isignal.tag)

        if system_signal is not None and "SYSTEM-SIGNAL-GROUP" in system_signal.tag:
            system_signals = ea.selector(system_signal, "SYSTEM-SIGNAL-REFS>>SYSTEM-SIGNAL-REF")
            get_signalgrp_and_signals(system_signal, system_signals, frame, group_id, ea)

            group_id = group_id + 1
            continue

        length = ea.get_child(isignal, "LENGTH")  # AR4 ?
        if length is None:
            length = ea.get_child(system_signal, "LENGTH")

        signal_min = None  # type: canmatrix.types.OptionalPhysicalValue
        signal_max = None  # type: canmatrix.types.OptionalPhysicalValue

        signal_description = ea.get_element_desc(system_signal)

        datatype = ea.follow_ref(system_signal, "DATA-TYPE-REF")
        if datatype is None:  # AR4?
            data_constr = None
            compu_method = None
            base_type = None
            for test_signal in [isignal, system_signal]:
                if data_constr is None:
                    data_constr = ea.follow_ref(test_signal, "DATA-CONSTR-REF")
                if compu_method is None:
                    compu_method = ea.follow_ref(test_signal, "COMPU-METHOD-REF")
                if base_type is None:
                    base_type = ea.follow_ref(test_signal, "BASE-TYPE-REF")

            # Only get min/max values of the internal
            # note: get_children with a nested path does not work on namespaced
            # arxml files (only the first path segment gets the namespace),
            # therefore collect the limits per DATA-CONSTR-RULE (#797)
            lowers = []  # type: typing.List[typing.Any]
            uppers = []  # type: typing.List[typing.Any]
            for rule in ea.get_children(data_constr, "DATA-CONSTR-RULE"):
                lowers.extend(ea.find_children_by_path(rule, "INTERNAL-CONSTRS/LOWER-LIMIT"))
                uppers.extend(ea.find_children_by_path(rule, "INTERNAL-CONSTRS/UPPER-LIMIT"))
            if not lowers:
                lower = None
            else:
                lower = lowers[0]
                for elem in lowers:
                    if decimal.Decimal(lower.text) > decimal.Decimal(elem.text):
                        lower = elem
            if not uppers:
                upper = None
            else:
                upper = uppers[0]
                for elem in uppers:
                    if decimal.Decimal(upper.text) < decimal.Decimal(elem.text):
                        upper = elem
        else:
            lower = ea.get_child(datatype, "LOWER-LIMIT")
            upper = ea.get_child(datatype, "UPPER-LIMIT")
            type_encoding = ea.get_child(datatype, "ENCODING")
            if type_encoding is not None:
                type_encoding = type_encoding.text

        if lower is not None and upper is not None:
            signal_min = float_factory(lower.text)
            signal_max = float_factory(upper.text)

        datdefprops = ea.get_child(datatype, "SW-DATA-DEF-PROPS")

        if compu_method is None and datdefprops is not None:
            compu_method = ea.follow_ref(datdefprops, "COMPU-METHOD-REF")
        if compu_method is None:  # AR4
            compu_method = ea.follow_ref(isignal, "COMPU-METHOD-REF")

            base_type = ea.follow_ref(isignal, "BASE-TYPE-REF")
            if base_type is None:
                # if not found, get/check if it's an autosar defined SwBaseType
                encoding = AutosarBasePlatformTypes.encoding_by_ref(ea.get_child(isignal, "BASE-TYPE-REF"))
            else:
                encoding = ea.get_child(base_type, "BASE-TYPE-ENCODING")
                if encoding is not None:
                    encoding = encoding.text
            if encoding is not None and encoding == "IEEE754":
                is_float = True
        if compu_method is None:
            #logger.debug('No Compmethod found!! - try alternate scheme 1.')
            networkrep = ea.get_child(isignal, "NETWORK-REPRESENTATION-PROPS")
            data_def_props_var = ea.get_child(networkrep, "SW-DATA-DEF-PROPS-VARIANTS")
            data_def_props_cond = ea.get_child(data_def_props_var, "SW-DATA-DEF-PROPS-CONDITIONAL")
            if data_def_props_cond is not None:
                try:
                    compu_method = ea.get_child(data_def_props_cond, "COMPU-METHOD")
                except:
                    logger.debug('No valid compu method found for this - check ARXML file!!')
                    compu_method = None
        if compu_method is None:
            logger.info('No valid compu method found for isignal/systemsignal {}/{} - check ARXML file!!'
                         .format(ea.get_short_name(isignal), ea.get_short_name(system_signal)))
        #####################################################################################################
        # no found compu-method fuzzy search in systemsignal:
        #####################################################################################################
        if compu_method is None:
            logger.debug('No Compmethod found!! - fuzzy search in syssignal.')
            compu_method = ea.follow_ref(system_signal, "COMPU-METHOD-REF")

        # decode compuMethod:
        value_ranges = []  # type: list
        (values, factor, offset, unit_elem, const) = decode_compu_method(compu_method, ea, float_factory, value_ranges)

        if signal_min is not None:
            signal_min *= factor
            signal_min += offset
        if signal_max is not None:
            signal_max *= factor
            signal_max += offset
        if signal_min is not None and signal_max is not None and signal_min > signal_max:  # negative factor
            signal_min, signal_max = signal_max, signal_min

        if base_type is None:
            base_type = ea.follow_ref(datdefprops, "BASE-TYPE-REF")
        if base_type is None and base_type_name is not None:
            # if not found, maybe we already know the base_type_name?
            (is_signed, is_float) = eval_type_of_signal(type_encoding, base_type_name, ea)
        elif base_type is not None:
            (is_signed, is_float) = eval_type_of_signal(type_encoding, base_type, ea)
        else:
            (is_signed, is_float) = eval_type_of_signal(type_encoding, None, ea)

        unit_element = ea.follow_ref(isignal, "UNIT-REF")
        physical_props = ea.get_child(system_signal, "PHYSICAL-PROPS")
        if unit_element is None and physical_props is not None:
            unit_element = ea.follow_ref(physical_props, "UNIT-REF")
        display_name = ea.get_child(unit_element, "DISPLAY-NAME")
        if display_name is not None:
            signal_unit = display_name.text or ""
        else:
            signal_unit = ""

        if unit_elem is not None:
            longname = ea.get_child(unit_elem, "LONG-NAME")
            #####################################################################################################
            # Modification to support obtaining the Signals Unit by DISPLAY-NAME. 07June16
            #####################################################################################################
            display_name = None
            try:
                display_name = ea.get_child(unit_elem, "DISPLAY-NAME")
            except:
                logger.debug('No Unit Display name found!! - using long name')
            if display_name is not None:
                signal_unit = display_name.text or ""
            else:
                l4 = ea.get_child(longname, "L-4")
                if l4 is not None:
                    signal_unit = l4.text or ""

        init_list = ea.selector(system_signal, ">INIT-VALUE-REF/VALUE")

        if len(init_list) == 0:
            init_list = ea.find_children_by_path(isignal, "INIT-VALUE/NUMERICAL-VALUE-SPECIFICATION/VALUE")  # #AR4.2
        if init_list:
            initvalue = init_list[0]
        else:
            initvalue = None

        isignal_name = ea.get_short_name(isignal)
        system_signal_name = ea.get_short_name(system_signal)
        compu_name = ea.get_short_name(compu_method)
        name = isignal_name if isignal_name else system_signal_name
        is_little_endian = False
        if motorola is not None:
            is_little_endian = ar_byteorder_is_little(motorola.text)
        else:
            logger.debug('no name byte order for signal' + name)

        if start_bit is None:
            logger.debug('no startBit for signal given')
        if length is None:
            logger.debug('no length for signal given')

        if start_bit is not None:
            new_signal = Signal(
                name,
                start_bit=_parse_integer(start_bit.text) + bit_offset,
                size=_parse_integer(length.text) if length is not None else 0,
                is_little_endian=is_little_endian,
                is_signed=is_signed,
                factor=factor,
                offset=offset,
                unit=signal_unit,
                receivers=receiver,
                multiplex=multiplex_id,
                comment=signal_description,
                is_float=is_float)

            if signal_min is not None:
                new_signal.min = signal_min
            if signal_max is not None:
                new_signal.max = signal_max
            if value_ranges:
                new_signal.scale_ranges.extend(value_ranges)

            if not new_signal.is_little_endian:
                # startbit of motorola coded signals are MSB in arxml
                new_signal.set_startbit(_parse_integer(start_bit.text) + bit_offset, bitNumbering=1)

            communication_direction = ea.selector(isignal, "<I-SIGNAL-TRIGGERING>I-SIGNAL-PORT-REF/COMMUNICATION-DIRECTION")
            if len(communication_direction) > 0:
                ecu = ea.get_ecu_instance(communication_direction[0])

                if communication_direction[0].text == "IN":
                    new_signal.add_receiver(ea.get_short_name(ecu))

            # TODO KONNI passt das jetzt so, eigentlich sollte es so passen
            # wenn keine Fehler mehr auftauchen, dann den kommentierten Teil löschen vor dem einchecken!
            # _base_type_name = None
            # if base_type is not None:
            #     _base_type_name = ea.get_child(base_type, "SHORT-NAME")
            #     _base_type_name = _base_type_name.text if _base_type_name is not None else None
            # # if _base_type_name is None:
            # #     # if not found, get/check if it's an autosar defined SwBaseType
            # #     _base_type_name = AutosarBasePlatformTypes.datatype_by_ref(ea.get_child(isignal, "BASE-TYPE-REF"))
            if base_type_name is not None and "boolean" == base_type_name:
                new_signal.add_values(1, "true")
                new_signal.add_values(0, "false")

            if initvalue is not None and initvalue.text is not None:
                initvalue.text = canmatrix.utils.guess_value(initvalue.text)

                try:
                    new_signal.initial_value = (float_factory(initvalue.text) * factor) + offset
                except decimal.InvalidOperation:
                    logger.error("could not decode value {}".format(initvalue.text))
            else:
                # no init-value found, check if existing initialized initial_value of Signal-object is between min/max,
                # if not => INVALID! => set it to min to at least not generate an invalid Signal
                if new_signal.min > new_signal.initial_value or new_signal.max < new_signal.initial_value:
                    new_signal.initial_value = new_signal.min

            for key, value in list(values.items()):
                new_signal.add_values(canmatrix.utils.decode_number(key, float_factory), value)
            if signal_name is not None:
                new_signal.add_attribute("LongName", signal_name)
            if compu_name is not None and compu_name:
                new_signal.add_attribute("CompuMethodName", compu_name)
            if isignal_name is not None and isignal_name:
                new_signal.add_attribute("ISignalName", isignal_name)
            if system_signal_name is not None and system_signal_name:
                new_signal.add_attribute("SysSignalName", system_signal_name)

            existing_signal = frame.signal_by_name(new_signal.name)
            if existing_signal is None:
                frame.add_signal(new_signal)
                imported_signals.append(new_signal)
            else:
                imported_signals.append(existing_signal)

            if ub_start_bit is not None:
                ub_name = name + "_UB"
                _init_value = 1 if generated_update_bits_init_to_1 else 0
                new_signal_ub = Signal(ub_name,
                                                 comment=f"Update-Bit for Signal '{name}'",
                                                 start_bit = _parse_integer(ub_start_bit.text),
                                                 size = 1,
                                                 is_signed = False,
                                                 unit = "Unitless",
                                                 initial_value=_init_value)
                existing_ub = frame.signal_by_name(ub_name)
                if existing_ub is None:
                    frame.add_signal(new_signal_ub)
                    imported_signals.append(new_signal_ub)
                else:
                    imported_signals.append(existing_ub)
    return imported_signals


def _get_multiplex_pdu_mappings(ipdu, ea):
    mappings = ea.selector(ipdu, "//I-SIGNAL-TO-I-PDU-MAPPING")
    if not mappings:
        mappings = ea.selector(ipdu, "//SIGNAL-TO-PDU-MAPPING")
    return mappings


def _import_multiplex_conditions(signals, parent, value, selector=None):
    if parent is None:
        return
    for signal in signals:
        if signal is not selector:
            signal.add_multiplexer_condition(parent, [[value, value]])


def _compact_multiplex_ranges(frame):
    """Merge adjacent selector codes and retain the legacy single-parent view."""
    for signal in frame.signals:
        conditions = signal.multiplexer_conditions
        for condition in conditions:
            ranges = sorted(condition.value_ranges)
            compacted = []
            for minimum, maximum in ranges:
                if compacted and minimum <= compacted[-1][1] + 1:
                    compacted[-1][1] = max(compacted[-1][1], maximum)
                else:
                    compacted.append([minimum, maximum])
            condition.value_ranges = compacted
        if len(conditions) == 1:
            condition = conditions[0]
            signal.muxer_for_signal = condition.parent
            signal.mux_val_grp = [list(value_range) for value_range in condition.value_ranges]
            if (not signal.is_multiplexer and len(condition.value_ranges) == 1
                    and condition.value_ranges[0][0] == condition.value_ranges[0][1]):
                signal.mux_val = condition.value_ranges[0][0]
                signal.multiplex = signal.mux_val


def _finish_multiplex_import(frame):
    _compact_multiplex_ranges(frame)
    roots = [
        signal for signal in frame.signals
        if signal.is_multiplexer and not signal.get_multiplexer_conditions() and signal.mux_val is None
    ]
    frame.is_complex_multiplexed = len(roots) > 1 or any(
        (signal.is_multiplexer and signal.get_multiplexer_conditions())
        or any(
            len(condition.value_ranges) != 1
            or condition.value_ranges[0][0] != condition.value_ranges[0][1]
            for condition in signal.get_multiplexer_conditions())
        for signal in frame.signals
    )
    if frame._has_multiplex_structure():
        frame.validate_multiplexing()


def _maps_field(signal, field):
    # type: (Signal, Signal) -> bool
    """Check if a signal has the bits of a field. The byte order makes no difference inside of one byte."""
    first_bit = field.get_startbit(bit_numbering=1, start_little=True)
    return (signal.size == field.size
            and signal.get_startbit(bit_numbering=1, start_little=True) == first_bit
            and (signal.is_little_endian == field.is_little_endian or first_bit % 8 + field.size <= 8))


def _import_multiplexed_ipdu(pdu, target_frame, multiplex_translation, ea, float_factory,
                             generated_update_bits_init_to_1, bit_offset=0,
                             inherited_parent=None, inherited_value=None):
    selector_byte_order = ea.get_child(pdu, "SELECTOR-FIELD-BYTE-ORDER")
    selector_len = ea.get_child(pdu, "SELECTOR-FIELD-LENGTH")
    selector_start = ea.get_child(pdu, "SELECTOR-FIELD-START-POSITION")
    if selector_len is None or selector_start is None:
        raise UnsupportedMultiplexError(
            "Multiplexed PDU {} in frame {} has no complete selector field".format(
                ea.get_element_name(pdu), target_frame.name))

    # The byte order is optional.
    is_little_endian = selector_byte_order is None or ar_byteorder_is_little(selector_byte_order.text)
    start_position = _parse_integer(selector_start.text) + bit_offset
    generic_multiplexor = Signal(
        "Multiplexor",
        start_bit=start_position,
        size=_parse_integer(selector_len.text),
        is_little_endian=is_little_endian,
        is_signed=False,
        multiplex="Multiplexor")
    if not is_little_endian:
        # The start position of a big-endian field is its MSB in ARXML.
        generic_multiplexor.set_startbit(start_position, bitNumbering=1)
    generic_multiplexor.initial_value = 0

    static_signals = []
    for static_part in ea.findall("STATIC-PART", pdu):
        ipdu = ea.follow_ref(static_part, "I-PDU-REF")
        if ipdu is None:
            raise UnsupportedMultiplexError(
                "Static part in PDU {} of frame {} has no PDU reference".format(
                    ea.get_element_name(pdu), target_frame.name))
        pdu_sig_mapping = _get_multiplex_pdu_mappings(ipdu, ea)
        static_signals.extend(get_signals(
            pdu_sig_mapping, target_frame, ea, None, float_factory, bit_offset=bit_offset,
            generated_update_bits_init_to_1=generated_update_bits_init_to_1))
        multiplex_translation[ea.get_element_name(ipdu)] = ea.get_element_name(pdu)

    selector_index = len(target_frame.signals)
    alternatives = []
    for alternative in ea.findall("DYNAMIC-PART-ALTERNATIVE", pdu):
        selector_id = ea.get_child(alternative, "SELECTOR-FIELD-CODE")
        ipdu = ea.follow_ref(alternative, "I-PDU-REF")
        if selector_id is None or ipdu is None:
            raise UnsupportedMultiplexError(
                "Dynamic alternative in PDU {} of frame {} has no selector code or PDU reference".format(
                    ea.get_element_name(pdu), target_frame.name))
        multiplex_translation[ea.get_element_name(ipdu)] = ea.get_element_name(pdu)
        signals = []
        if "MULTIPLEXED-I-PDU" not in ipdu.tag:
            pdu_sig_mapping = _get_multiplex_pdu_mappings(ipdu, ea)
            signals = get_signals(
                pdu_sig_mapping, target_frame, ea, None, float_factory, bit_offset=bit_offset,
                generated_update_bits_init_to_1=generated_update_bits_init_to_1)
        alternatives.append((_parse_integer(selector_id.text), ipdu, signals))

    # The selector can be mapped in the static part or, once for each alternative, in the dynamic part.
    selectors = [
        signal
        for signals in [static_signals] + [signals for _, _, signals in alternatives]
        for signal in signals
        if _maps_field(signal, generic_multiplexor)]
    if not selectors:
        multiplexor = generic_multiplexor
        base_name = multiplexor.name
        suffix = 2
        while target_frame.signal_by_name(multiplexor.name) is not None:
            multiplexor.name = "{}_{}".format(base_name, suffix)
            suffix += 1
        target_frame.signals.insert(selector_index, multiplexor)
    else:
        # Reuse the mapped signal to preserve its name, scaling and other properties.
        multiplexor = selectors[0]
        multiplexor.multiplex = multiplexor.multiplex_setter("Multiplexor")
        target_frame.signals = [
            signal for signal in target_frame.signals
            if signal is multiplexor or not any(signal is selector for selector in selectors)]

    _import_multiplex_conditions(static_signals, inherited_parent, inherited_value, selector=multiplexor)
    if inherited_parent is not None:
        multiplexor.add_multiplexer_condition(inherited_parent, [[inherited_value, inherited_value]])

    for value, ipdu, signals in alternatives:
        if "MULTIPLEXED-I-PDU" in ipdu.tag:
            _import_multiplexed_ipdu(
                ipdu, target_frame, multiplex_translation, ea, float_factory,
                generated_update_bits_init_to_1, bit_offset=bit_offset,
                inherited_parent=multiplexor.name, inherited_value=value)
        else:
            _import_multiplex_conditions(signals, multiplexor.name, value, selector=multiplexor)
    return multiplexor


def get_frame_from_multiplexed_ipdu(pdu, target_frame, multiplex_translation, ea, float_factory,
                                    generated_update_bits_init_to_1: bool, bit_offset=0):
    _import_multiplexed_ipdu(
        pdu, target_frame, multiplex_translation, ea, float_factory,
        generated_update_bits_init_to_1, bit_offset=bit_offset)
    _finish_multiplex_import(target_frame)


def containters_are_little_endian(ea):
    # type: (Earxml) -> bool
    container_i_pdu_header_byte_orders = ea.findall("CONTAINER-I-PDU-HEADER-BYTE-ORDER")
    if len(container_i_pdu_header_byte_orders) > 0:
        return ar_byteorder_is_little(container_i_pdu_header_byte_orders[0].text)
    logger.debug("CONTAINER-I-PDU-HEADER-BYTE-ORDER not found (default big endian)")
    return False


# def _get_secOC_properties(ea, pdu) -> (canmatrix.AutosarSecOCProperties|None, canmatrix.PDU|None):
def _get_secOC_properties(ea, pdu, secured_pdu_trigger):
    if pdu is None or 'SECURED-I-PDU' not in pdu.tag:
        return None, None

    # info about cryptographic-pdu:
    # in a cryptographic-i-pdu the authentic-pdu is NOT a payload of the secured-id-pdu,
    # authentic-pdu and secured-i-pdu are two different pdus which are transmitted
    # separately (in a container-pdu without header/fixed sub-pdu positions)
    # a cryptographic-pdu may can contain a message-link where a some bytes (len and pos defined
    # by MESSAGE-LINK-LENGTH/-POSITION) of the authentic-pdu are copied to the secured-i-pdu

    try:
        secured_i_pdu_name = ea.get_element_name(pdu)
        secured_i_pdu_length = _parse_integer(ea.get_child(pdu, "LENGTH").text)

        _tmp_ele = ea.get_child(pdu, "USE-AS-CRYPTOGRAPHIC-I-PDU")
        use_as_cryptographic_i_pdu = _tmp_ele.text if _tmp_ele is not None \
            else "False"
        use_as_cryptographic_i_pdu = True if use_as_cryptographic_i_pdu.lower() == 'true' else False

        # depending on the arxml-file secoc-related information can be found directly in the SECURE-I-PDU,
        # or if not, they are defined in the AUTHENTICATION-PROPS-REF or FRESHNESS-PROPS-REF
        secured_ipdu_secoc = ea.get_child(pdu, "SECURE-COMMUNICATION-PROPS")
        auth_props = ea.selector(pdu, ">AUTHENTICATION-PROPS-REF")
        auth_props = auth_props[0] if len(auth_props) == 1 else None
        freshness_props = ea.selector(pdu, ">FRESHNESS-PROPS-REF")
        freshness_props = freshness_props[0] if len(freshness_props) == 1 else None
        payload_pdu_trigger = ea.selector(pdu, ">PAYLOAD-REF")
        payload_pdu_trigger = payload_pdu_trigger[0] if len(payload_pdu_trigger) == 1 else None
        secured_pdu_port = ea.selector(secured_pdu_trigger, ">I-PDU-PORT-REF")
        secured_pdu_port = secured_pdu_port[0] if len(secured_pdu_port) == 1 else None
        # payload_i_pdu_port = ea.selector(payload_pdu_trigger, ">I-PDU-PORT-REF")
        # payload_i_pdu_port = payload_i_pdu_port[0] if len(payload_i_pdu_port) == 1 else None

        _tmp_ele = ea.get_child(secured_ipdu_secoc, "AUTH-ALGORITHM")
        if _tmp_ele is None and auth_props is not None:
            _tmp_ele = ea.get_child(auth_props, "AUTH-ALGORITHM")
        auth_algorithm = _tmp_ele.text if _tmp_ele is not None else None

        _tmp_ele = ea.get_child(secured_ipdu_secoc, "AUTH-INFO-TX-LENGTH")
        if _tmp_ele is None and auth_props is not None:
            _tmp_ele = ea.get_child(auth_props, "AUTH-INFO-TX-LENGTH")
        auth_tx_length = _parse_integer(_tmp_ele.text) if _tmp_ele is not None else None

        _tmp_ele = ea.get_child(secured_ipdu_secoc, "DATA-ID")
        data_id = _parse_integer(_tmp_ele.text) if _tmp_ele is not None else None

        _tmp_ele = ea.get_child(secured_ipdu_secoc, "FRESHNESS-VALUE-ID")
        freshness_value_id = _parse_integer(_tmp_ele.text) if _tmp_ele is not None else None

        _tmp_ele = ea.get_child(secured_ipdu_secoc, "FRESHNESS-VALUE-LENGTH")
        if _tmp_ele is None and freshness_props is not None:
            _tmp_ele = ea.get_child(freshness_props, "FRESHNESS-VALUE-LENGTH")
        freshness_bit_length = _parse_integer(_tmp_ele.text) if _tmp_ele is not None else None

        _tmp_ele = ea.get_child(secured_ipdu_secoc, "FRESHNESS-VALUE-TX-LENGTH")
        if _tmp_ele is None and freshness_props is not None:
            _tmp_ele = ea.get_child(freshness_props, "FRESHNESS-VALUE-TX-LENGTH")
        freshness_tx_length = _parse_integer(_tmp_ele.text) if _tmp_ele is not None else None

        _tmp_ele = ea.get_child(secured_ipdu_secoc, "MESSAGE-LINK-LENGTH")
        message_link_length = _parse_integer(_tmp_ele.text) if _tmp_ele is not None else None

        _tmp_ele = ea.get_child(secured_ipdu_secoc, "MESSAGE-LINK-POSITION")
        message_link_position = _parse_integer(_tmp_ele.text) if _tmp_ele is not None else None

        _tmp_ele = ea.get_child(secured_pdu_port, "KEY-ID")
        key_id = _parse_integer(_tmp_ele.text) if _tmp_ele is not None else None

    except Exception as e:
        logger.warning(f"Unable to get SecOC-Properties for {ea.get_element_name(pdu)}", exc_info=True)
        return None, None

    authentic_pdu = ea.selector(payload_pdu_trigger, ">I-PDU-REF")
    if not authentic_pdu:
        logger.error("SecuredIPdu %r is missing Payload", ea.get_short_name(pdu))
        return None, None
    if isinstance(authentic_pdu, list):
        authentic_pdu = authentic_pdu[0]

    authentic_i_pdu_name = ea.get_element_name(authentic_pdu)
    authentic_pdu_length = _parse_integer(ea.get_child(authentic_pdu, "LENGTH").text)

    secOC_properties = AutosarSecOCProperties(secured_i_pdu_name,
                                                        authentic_i_pdu_name,
                                                        auth_algorithm,
                                                        authentic_pdu_length,
                                                        secured_i_pdu_length,
                                                        auth_tx_length,
                                                        data_id,
                                                        freshness_value_id,
                                                        freshness_bit_length,
                                                        freshness_tx_length,
                                                        use_as_cryptographic_i_pdu,
                                                        message_link_length,
                                                        message_link_position,
                                                        key_id=key_id,
                                                        )
    return secOC_properties, authentic_pdu


def _add_autosar_secoc_signals_to_parent(parent):
    """single method for Frame and Pdu
    used to add SecOC related signals to pdu and frame, based on secOC_properties as stored in the object itself.
    do NOTHING if no secOC_properties are present!

    Note: atm canmatrix is handling Autosar-ARXML Frame which only points to a signal-i-pdu NOT as a Frame containing
          a PDU, it is handled/stored as Frame-Only. But container-i-pdus are handled/stored as Frame containing PDUs.
          Therefore, this method (and secOC_properties) is needed for the Frame AND the PDU (even if this is only
          part of PDUs according to Autosar).

    :param Frame|Pdu parent: Frame or Pdu to process
    :return: None
    """
    if not hasattr(parent, "secOC_properties") or parent.secOC_properties is None:
        return
    _secOC_properties = parent.secOC_properties

    # info: secOC_properties.freshness_tx_length, secOC_properties.auth_tx_length
    #       and secOC_properties.message_link_length are in bit and NOT byte!!!

    # structure/order of a secured-i-pdu:
    #    secured-i-pdu header: Optional, not implemented in canmatrix at the moment
    #    authentic-pdu (here the parent): use_as_cryptographic_i_pdu == False: mandatory, if True: not allowed
    #    Truncated Freshness
    #    Truncated Auth-Info (cmac)
    #    Message-Link: Optional, only used if use_as_cryptographic_i_pdu == True and message_link_length > 0

    # get the correct start_bit position
    if _secOC_properties.use_as_cryptographic_i_pdu == True:
        _start_base_bit = 0
    else:
        _start_base_bit = _secOC_properties.authentic_pdu_length * 8

    # set shortcuts for different lengths
    if _secOC_properties.freshness_tx_length and _secOC_properties.freshness_tx_length > 0:
        _fv_tx_len = _secOC_properties.freshness_tx_length
    else:
        _fv_tx_len = 0
    if _secOC_properties.auth_tx_length and _secOC_properties.auth_tx_length > 0:
        _auth_tx_len = _secOC_properties.auth_tx_length
    else:
        _auth_tx_len = 0
    if _secOC_properties.message_link_length and _secOC_properties.message_link_length > 0:
        _msg_lnk_len = _secOC_properties.message_link_length
    else:
        _msg_lnk_len = 0

    # add needed signals
    if _fv_tx_len > 0:
        freshness_name = f"{parent.name}_Freshness"
        signal_freshness = Signal(freshness_name,
                                            comment='Truncated Freshness-Value',
                                            start_bit=_start_base_bit,
                                            size=_fv_tx_len,
                                            is_signed=False,
                                            is_little_endian=False,
                                            unit="Unitless")
        parent.add_signal(signal_freshness)

    if _auth_tx_len > 0:
        authinfo_name = f"{parent.name}_AuthInfo"
        signal_authinfo = Signal(authinfo_name,
                                           comment='Truncated Auth-Info',
                                           start_bit=_start_base_bit + _fv_tx_len,
                                           size=_auth_tx_len,
                                           is_signed=False,
                                           is_little_endian=False,
                                           unit="Unitless")
        parent.add_signal(signal_authinfo)
    if _secOC_properties.use_as_cryptographic_i_pdu == True and _msg_lnk_len > 0:
        message_link_name = f"{parent.name}_MsgLink"
        signal_msglnk = Signal(message_link_name,
                                         comment='Message-Link Value',
                                         start_bit=_start_base_bit + _fv_tx_len + _auth_tx_len,
                                         size=_msg_lnk_len,
                                         is_signed=False,
                                         is_little_endian=False,
                                         unit="Unitless")
        parent.add_signal(signal_msglnk)


def get_frame_from_container_ipdu(pdu, target_frame, ea, float_factory, headers_are_littleendian,
                                  generated_update_bits_init_to_1: bool):
    target_frame.is_fd = True
    pdus = ea.follow_all_ref(pdu, "CONTAINED-PDU-TRIGGERING-REF")
    header_type = ea.get_child(pdu, "HEADER-TYPE").text

    header_type_params = {
        "SHORT-HEADER": (24, 8),
        "LONG-HEADER": (32, 32),
    }
    if header_type in header_type_params:
        mux_size = header_type_params[header_type]
        target_frame.add_signal(
            Signal(
                start_bit=0, size=mux_size[0], name="Header_ID", is_little_endian=headers_are_littleendian,
                is_signed=False
            )
        )
        target_frame.add_signal(
            Signal(
                start_bit=mux_size[0], size=mux_size[1], name="Header_DLC", is_little_endian=headers_are_littleendian,
                is_signed=False
            )
        )
    ipdus_refs = []
    for cpdu in pdus:
        ipdu = ea.follow_ref(cpdu, "I-PDU-REF")
        if ipdu in ipdus_refs:
            continue
        try:
            if header_type == "SHORT-HEADER":
                header_id = ea.get_child(ipdu, "HEADER-ID-SHORT-HEADER").text
            elif header_type == "LONG-HEADER":
                header_id = ea.get_child(ipdu, "HEADER-ID-LONG-HEADER").text
            else:
                # none type
                header_id = None
        except AttributeError:
            header_id = None
        if header_id is not None:
            header_id = _parse_integer(header_id)

        ipdu_name = ea.get_element_name(ipdu)

        # check/get secoc-stuff
        _secoc_properties, authentic_pdu = _get_secOC_properties(ea, ipdu, cpdu)
        if (_secoc_properties is not None and authentic_pdu is not None
                and _secoc_properties.use_as_cryptographic_i_pdu == False):
            # in case of a 'normal' secured-i-pdu, copy the authentic-pdu over the secured-i-pdu
            #
            # hint: copy the authentic/payload-pdu over the secured-i-pdu and adding signals to the pdu is
            # in terms of SecOC-Specification incorrect (also practically/logically incorrect,
            # because it is the wrong pdu-name)
            # but as long as canmatrix does not support 'a pdu containing another pdu' this is the only acceptable
            # workaround
            ipdu = authentic_pdu
            ipdu_name = ea.get_element_name(ipdu)  # get it once more after copy authentic-pdu over
            logger.info("found secured pdu '%s', dissolved to '%s'", _secoc_properties.secured_i_pdu_name,
                        ipdu_name)

        # this need to be done AFTER the SECURED-I-PDU handling, otherwise the timing-specifications are wrong!
        ipdus_refs.append(ipdu)
        timing_spec = ea.get_child(ipdu, "I-PDU-TIMING-SPECIFICATION")
        if timing_spec is None:
            timing_spec = ea.get_child(ipdu, "I-PDU-TIMING-SPECIFICATIONS")
        cyclic_timing = ea.get_child(timing_spec, "CYCLIC-TIMING")
        repeating_time = ea.get_child(cyclic_timing, "REPEATING-TIME")
        cycle_time = 0
        value = ea.get_child(repeating_time, "VALUE")
        if value is not None:
            cycle_time = int(float_factory(value.text) * 1000)
        else:
            time_period = ea.get_child(cyclic_timing, "TIME-PERIOD")
            value = ea.get_child(time_period, "VALUE")
            if value is not None:
                cycle_time = int(float_factory(value.text) * 1000)
        # TODO maybe we need to refactor getting the offset for secured-i-pdus to get the offset BEFORE we
        # copy the authentic/payload-PDU over the ipdu. need to be clarified. For the moment leave it as it was.
        # until now we have not seen an non-cryptographic secured-i-pdu inside
        # an static-container-PDU (=without header) (only in that veeeery specific situation it's important)
        try:
            offset_bytes = _parse_integer(ea.get_child(ipdu, "OFFSET").text)
        except:
            if header_id is None:
                logger.error(f"PDU {ipdu_name} is a Container-sub-PDU with no header, but NO PDU offset was found! "
                             f"(will most likely result in wrong encoding/decoding!) - check ARXML file!!")
            offset_bytes = 0

        try:
            pdu_type = ipdu.attrib["DEST"]
        except KeyError:
            pdu_type = ""
        try:
            pdu_port_type = ea.get_child(cpdu, "I-PDU-PORT-REF").attrib["DEST"]
        except (AttributeError, KeyError):
            pdu_port_type = ""
        if _secoc_properties is not None:
            # use the correct length for SECURED-I-PDU
            # WARNING: for SECURED-I-PDU (which is not a cryptographic-pdu) inside an CONTAINER-I-PDU the length
            #          of the PDU with the name of the authentic-pdu DOES NOT match
            #          the length of the PDU as in the arxml-file
            #  Reason: we need added the SecOC-related signals (truncated freshness and trunctated cmac) to the PDU
            #          as adding this to the frame is not possible at dynamic container-pdus
            # this is the only acceptable/possible solution in canmatrix at the moment
            ipdu_length = _secoc_properties.secured_i_pdu_length
        else:
            ipdu_length = _parse_integer(ea.get_child(ipdu, "LENGTH").text)
        ipdu_triggering_name = ea.get_element_name(cpdu)
        target_pdu = Pdu(name=ipdu_name, size=ipdu_length, id=header_id,
                                   triggering_name=ipdu_triggering_name, pdu_type=pdu_type,
                                   port_type=pdu_port_type, cycle_time=cycle_time,
                                   secOC_properties=_secoc_properties,
                                   offset_bytes=offset_bytes)

        # for a secured-id-pdu which is contained in a container-i-pdu it is NOT possible to add the SecOC-signals
        # to the frame, so we HAVE to add it to the authentic-pdu (which is incorrect, see hint above).
        _add_autosar_secoc_signals_to_parent(target_pdu)  # add secoc-related signals to PDU
        pdu_sig_mapping = ea.get_children(ipdu, "I-SIGNAL-TO-I-PDU-MAPPING")
        get_signals(pdu_sig_mapping, target_pdu, ea, None, float_factory, bit_offset=0,
                    generated_update_bits_init_to_1=generated_update_bits_init_to_1)
        target_frame.add_pdu(target_pdu)


def _get_timing_specification(pdu, ea, float_factory):
    """Get the timing of a PDU.

    A multiplexed PDU has no timing in AUTOSAR 4, only the PDUs of its static and dynamic parts have one.
    The frame is sent as often as the fastest of them."""
    for tag in ("I-PDU-TIMING-SPECIFICATION", "I-PDU-TIMING-SPECIFICATIONS"):  # AR 3, AR 4
        timing_spec = ea.get_child(pdu, tag)
        if timing_spec is not None:
            return timing_spec
    if pdu is None or "MULTIPLEXED-I-PDU" not in pdu.tag:
        return None

    def cycle_time(timing_spec):
        cyclic_timing = ea.get_child(timing_spec, "CYCLIC-TIMING")
        for tag in ("REPEATING-TIME", "TIME-PERIOD"):
            value = ea.get_child(ea.get_child(cyclic_timing, tag), "VALUE")
            if value is not None:
                return float_factory(value.text)
        return float("inf")

    parts = ea.findall("STATIC-PART", pdu) + ea.findall("DYNAMIC-PART-ALTERNATIVE", pdu)
    timing_specs = [_get_timing_specification(ea.follow_ref(part, "I-PDU-REF"), ea, float_factory) for part in parts]
    return min((spec for spec in timing_specs if spec is not None), key=cycle_time, default=None)


def store_frame_timings(target_frame, cyclic_timing, event_timing, minimum_delay, repeats, starting_time, time_offset,
                        repeating_time, ea, time_period, float_factory):
    if cyclic_timing is not None and event_timing is not None:
        target_frame.add_attribute("GenMsgSendType", "cyclicAndSpontanX")  # CycleAndSpontan
        if minimum_delay is not None:
            target_frame.add_attribute("GenMsgDelayTime", str(int(float_factory(minimum_delay.text) * 1000)))
        if repeats is not None:
            target_frame.add_attribute("GenMsgNrOfRepetitions", repeats.text)
    elif cyclic_timing is not None:
        target_frame.add_attribute("GenMsgSendType", "cyclicX")  # CycleX
        if minimum_delay is not None:
            target_frame.add_attribute("GenMsgDelayTime", str(int(float_factory(minimum_delay.text) * 1000)))
        if repeats is not None:
            target_frame.add_attribute("GenMsgNrOfRepetitions", repeats.text)
    else:
        target_frame.add_attribute("GenMsgSendType", "spontanX")  # Spontan
        if minimum_delay is not None:
            target_frame.add_attribute("GenMsgDelayTime", str(int(float_factory(minimum_delay.text) * 1000)))
        if repeats is not None:
            target_frame.add_attribute("GenMsgNrOfRepetitions", repeats.text)

    if starting_time is not None:
        value = ea.get_child(starting_time, "VALUE")
        target_frame.add_attribute("GenMsgStartDelayTime", str(int(float_factory(value.text) * 1000)))
    elif cyclic_timing is not None:
        value = ea.get_child(time_offset, "VALUE")
        if value is not None:
            target_frame.add_attribute("GenMsgStartDelayTime", str(int(float_factory(value.text) * 1000)))

    value = ea.get_child(repeating_time, "VALUE")
    if value is not None:
        target_frame.cycle_time = int(float_factory(value.text) * 1000)
    elif cyclic_timing is not None:
        value = ea.get_child(time_period, "VALUE")
        if value is not None:
            target_frame.cycle_time = int(float_factory(value.text) * 1000)


def get_frame(frame_triggering, ea, multiplex_translation, float_factory, headers_are_littleendian,
              generated_update_bits_init_to_1):
    # type: (_Element, Earxml, dict, typing.Callable, bool, bool) -> typing.Union[Frame, None]
    global frames_cache

    def set_frame_trigger_attributes_to_frame(frame_triggering, _frame):
        arbitration_id = _parse_integer(ea.get_child(frame_triggering, "IDENTIFIER").text)
        address_mode = ea.get_child(frame_triggering, "CAN-ADDRESSING-MODE")
        frame_rx_behaviour_elem = ea.get_child(frame_triggering, "CAN-FRAME-RX-BEHAVIOR")
        frame_tx_behaviour_elem = ea.get_child(frame_triggering, "CAN-FRAME-TX-BEHAVIOR")
        is_fd_elem = ea.get_child(frame_triggering, "CAN-FD-FRAME-SUPPORT")
        if address_mode is not None and address_mode.text == 'EXTENDED':
            _frame.arbitration_id = ArbitrationId(arbitration_id, extended=True)
        else:
            _frame.arbitration_id = ArbitrationId(arbitration_id, extended=False)

        if (frame_rx_behaviour_elem is not None and frame_rx_behaviour_elem.text == 'CAN-FD') or \
                (frame_tx_behaviour_elem is not None and frame_tx_behaviour_elem.text == 'CAN-FD') or \
                (is_fd_elem is not None and is_fd_elem.text.lower() == 'true'):
            _frame.is_fd = True
        else:
            _frame.is_fd = False

    frame_elem = ea.follow_ref(frame_triggering, "FRAME-REF")
    frame_trig_name_elem = ea.get_child(frame_triggering, "SHORT-NAME")
    if frame_trig_name_elem is None:
        # a Frame-Triggering without SHORT-NAME has no usable name; warn + skip
        # instead of crashing the whole import (importer pattern from #1113/#1119)
        logger.warning("Frame-Triggering without SHORT-NAME, skipping it")
        return None
    logger.debug("processing Frame-Trigger: %s", frame_trig_name_elem.text)
    arb_id = ea.get_child(frame_triggering, "IDENTIFIER")
    if arb_id is None:
        logger.info("found Frame-Trigger %s without arbitration id", frame_trig_name_elem.text)
        return None

    pdu_trigger = ea.selector(frame_triggering, ">I-PDU-TRIGGERING-REF")
    if len(pdu_trigger) == 0:
        pdu_trigger = ea.selector(frame_triggering, ">PDU-TRIGGERING-REF")
    if len(pdu_trigger) == 1:
        pdu_trigger = pdu_trigger[0]
    else:
        logger.debug(f"Frame-Trigger '{frame_trig_name_elem.text}' not a single PDU-Trigger found!")
        pdu_trigger = None

    if frame_elem is not None:
        logger.debug("Frame: %s", ea.get_element_name(frame_elem))
        if frame_elem in frames_cache:
            # if we use some kind of cache for the frame, we need to take over the information which depends on
            # the frame-triggering. otherwise we got wrong frames (e.g. wrong/duplicated IDs)
            _f = copy.deepcopy(frames_cache[frame_elem])
            set_frame_trigger_attributes_to_frame(frame_triggering, _f)
            return copy.deepcopy(_f)
        dlc_elem = ea.get_child(frame_elem, "FRAME-LENGTH")
        if dlc_elem is None:
            logger.warning("Frame %s without FRAME-LENGTH, skipping it", ea.get_element_name(frame_elem))
            return None
        # pdu_mapping = ea.get_child(frame_elem, "PDU-TO-FRAME-MAPPING")
        # pdu = ea.follow_ref(pdu_mapping, "PDU-REF")  # SIGNAL-I-PDU
        pdu = ea.follow_ref(frame_elem, "PDU-REF")  # SIGNAL-I-PDU

        # pdu_name = ea.get_element_name(pdu)
        # target_pdu = Pdu(name=pdu_name)

        _secoc_properties, authentic_pdu = _get_secOC_properties(ea, pdu, pdu_trigger)
        if (_secoc_properties is not None and authentic_pdu is not None
                and _secoc_properties.use_as_cryptographic_i_pdu == False):
            # in case of an SECURE-I-PDU which is NOT a cryptographic-pdu:
            # copy the authentic/payload pdu OVER the secure-i-pdu
            #
            # hint: copy the authentic/payload-pdu over the secured-i-pdu and adding signals to the frame is
            # in terms of SecOC-Specification incorrect (also practically/logically incorrect,
            # because it is the wrong pdu-name)
            # but as long as canmatrix does not support 'a pdu containing another pdu' this is the only acceptable
            # workaround
            pdu = authentic_pdu

        new_frame = Frame(ea.get_element_name(frame_elem), size=_parse_integer(dlc_elem.text),
                                    secOC_properties=_secoc_properties)
        # adding the SecOC-signals to the Frame is technically/logically incorrect, but as long as canmatrix
        # does not support "a pdu containing another pdu" this is the only acceptable workaround
        _add_autosar_secoc_signals_to_parent(new_frame)  # add secoc-realted signals to Frame
        # new_frame.add_pdu(target_pdu)

        comment = ea.get_element_desc(frame_elem)
        if pdu is not None:
            new_frame.add_attribute("PduName", ea.get_short_name(pdu))
        new_frame.add_attribute("FrameTriggeringName", ea.get_short_name(frame_triggering))

        if comment is not None:
            new_frame.add_comment(comment)
    else:
        # without frameinfo take short-name of frametriggering and dlc = 8
        logger.debug("Frame-Trigger %s has no FRAME-REF", frame_trig_name_elem.text)
        pdu = ea.selector(pdu_trigger, ">I-PDU-REF") # AR4.2
        if len(pdu) > 0:
            pdu = pdu[0]
        else:
            pdu = None
        dlc_elem = ea.get_child(pdu, "LENGTH")
        arbitration_id = _parse_integer(arb_id.text)
        new_frame = Frame(frame_trig_name_elem.text, arbitration_id=arbitration_id,
                                    # documented fallback for missing LENGTH: dlc = 8
                                    size=int(_parse_integer(dlc_elem.text) / 8) if dlc_elem is not None else 8)
        if pdu is not None:
            new_frame.add_attribute("PduName", ea.get_short_name(pdu))
        new_frame.add_attribute("FrameTriggeringName", ea.get_short_name(frame_triggering))

    if pdu is None:
        logger.error("Frame %r has no PDU", new_frame.name)
    else:
        new_frame.pdu_name = ea.get_element_name(pdu)
        logger.debug("PDU: " + new_frame.pdu_name)

    if new_frame.comment is None:
        new_frame.add_comment(ea.get_element_desc(pdu))

    set_frame_trigger_attributes_to_frame(frame_triggering, new_frame)

    timing_spec = _get_timing_specification(pdu, ea, float_factory)

    cyclic_timing = ea.get_child(timing_spec, "CYCLIC-TIMING")
    repeating_time = ea.get_child(cyclic_timing, "REPEATING-TIME")

    event_timing = ea.get_child(timing_spec, "EVENT-CONTROLLED-TIMING")
    repeats = ea.get_child(event_timing, "NUMBER-OF-REPEATS")
    minimum_delay = ea.get_child(timing_spec, "MINIMUM-DELAY")
    starting_time = ea.get_child(timing_spec, "STARTING-TIME")

    time_offset = ea.get_child(cyclic_timing, "TIME-OFFSET")
    time_period = ea.get_child(cyclic_timing, "TIME-PERIOD")

    store_frame_timings(new_frame, cyclic_timing, event_timing, minimum_delay, repeats, starting_time, time_offset,
                        repeating_time, ea, time_period, float_factory)

    if pdu is not None:
        mapped_pdus = []
        if frame_elem is not None and _secoc_properties is None:
            pdu_mappings = ea.get_child(frame_elem, "PDU-TO-FRAME-MAPPINGS")
            for mapping in ea.get_children(pdu_mappings, "PDU-TO-FRAME-MAPPING"):
                mapped_pdu = ea.follow_ref(mapping, "PDU-REF")
                start_position = ea.get_child(mapping, "START-POSITION")
                if mapped_pdu is not None:
                    bit_offset = _parse_integer(start_position.text) if start_position is not None else 0
                    byte_order = ea.get_child(mapping, "PACKING-BYTE-ORDER")
                    if byte_order is not None and not ar_byteorder_is_little(byte_order.text):
                        # A PDU is byte aligned. With the most significant byte first, the position
                        # is bit 7 of its first byte (7, 15, 23, ...) and not bit 0 (0, 8, 16, ...).
                        bit_offset -= bit_offset % 8
                    mapped_pdus.append((mapped_pdu, bit_offset))
        if not mapped_pdus:
            mapped_pdus = [(pdu, 0)]
        has_multiplexed_pdu = False
        for mapped_pdu, bit_offset in mapped_pdus:
            if "MULTIPLEXED-I-PDU" in mapped_pdu.tag:
                _import_multiplexed_ipdu(
                    mapped_pdu, new_frame, multiplex_translation, ea, float_factory,
                    generated_update_bits_init_to_1, bit_offset=bit_offset)
                has_multiplexed_pdu = True
            elif mapped_pdu.tag == ea.ns + "CONTAINER-I-PDU":
                if bit_offset:
                    raise UnsupportedMultiplexError(
                        "Contained PDU mappings with a bit offset are not supported in frame {}".format(
                            new_frame.name))
                get_frame_from_container_ipdu(
                    mapped_pdu, new_frame, ea, float_factory, headers_are_littleendian,
                    generated_update_bits_init_to_1)
            else:
                pdu_sig_mapping = ea.selector(mapped_pdu, "//I-SIGNAL-TO-I-PDU-MAPPING")
                if pdu_sig_mapping:
                    get_signals(
                        pdu_sig_mapping, new_frame, ea, None, float_factory, bit_offset=bit_offset,
                        generated_update_bits_init_to_1=generated_update_bits_init_to_1)
                elif len(mapped_pdus) == 1 and bit_offset == 0:
                    # Seen some pdu_sig_mapping being [] and not None with some arxml 4.2
                    update_frame_with_pdu_triggerings(
                        new_frame, ea, frame_triggering, float_factory,
                        generated_update_bits_init_to_1)
        if has_multiplexed_pdu:
            _finish_multiplex_import(new_frame)
    else:
        # AR 4.2
        update_frame_with_pdu_triggerings(
            new_frame, ea, frame_triggering, float_factory, generated_update_bits_init_to_1)

    if new_frame.is_pdu_container and new_frame.cycle_time == 0:
        # TODO refactoring needed!
        # TODO it IS absolutely okay, and also seen in real-world systems that the cycle-times of the container-pdu
        # TODO and sub-pdus differ (differ from container to sub-pdu BUT also from sub-pdu to sub-pdu)
        # TODO that is an KEY-FEATURE (!!!) of dynamic container-pdus
        # TODO often the cycle-time of the container-pdu is 0 and the sub-pdus has different cycle-times
        # TODO setting here the container-cycle-time to the shortest cycle-time of all sub-pdus is incorrect and
        # TODO can lead into wrong behavior.
        # TODO need to be refactored, for the moment at least changed the logger-output from error to info (because
        # TODO it is NOT an error) and add the information to which cycle-time the frame is updated.
        # TODO need to be clarified why this was added? was there any specific reason for this?
        cycle_times = {pdu.cycle_time for pdu in new_frame.pdus}
        if len(cycle_times) > 1:
            logger.info("%s is pdu-container(frame) with different cycle times (%s), frame cycle-time: %s. "
                        "Set Frame-cycle-time to {min(cycle_times)}",
                           new_frame.name, cycle_times, new_frame.cycle_time)
        new_frame.cycle_time = min(cycle_times)
    new_frame.fit_dlc()
    if frame_elem is not None:
        frames_cache[frame_elem] = new_frame

    return copy.deepcopy(new_frame)


def update_frame_with_pdu_triggerings(frame, ea, frame_triggering, float_factory, generated_update_bits_init_to_1):
    # type: (Frame, Earxml, _Element, typing.Callable, bool) -> None
    """Update frame with signals from PDU Triggerings."""
    pdu_trigs = ea.follow_all_ref(frame_triggering, "PDU-TRIGGERINGS-REF")
    if pdu_trigs is not None:
        for pdu_trig in pdu_trigs:
            trig_ref_cond = ea.get_child(pdu_trig, "PDU-TRIGGERING-REF-CONDITIONAL")
            trigs = ea.follow_ref(trig_ref_cond, "PDU-TRIGGERING-REF")
            ipdus = ea.follow_ref(trigs, "I-PDU-REF")

            signal_to_pdu_maps = ea.get_child(ipdus, "I-SIGNAL-TO-PDU-MAPPINGS")
            if signal_to_pdu_maps is None:
                signal_to_pdu_maps = ea.get_child(ipdus, "I-SIGNAL-TO-I-PDU-MAPPINGS")

            if signal_to_pdu_maps is None:
                logger.debug(
                    "AR4.x PDU %s no SIGNAL-TO-PDU-MAPPINGS found - no signal extraction!",
                    ea.get_element_name(ipdus)
                )

            # signal_to_pdu_map = get_children(signal_to_pdu_maps, "I-SIGNAL-TO-I-PDU-MAPPING", arDict, ns)
            # TODO(#1107): pre-existing "todo BUG expects list, not item" - fix semantics
            # pending owner decision, see PR text
            get_signals(signal_to_pdu_maps, frame, ea, None, float_factory,  # type: ignore[arg-type]
                        generated_update_bits_init_to_1=generated_update_bits_init_to_1)
    else:
        logger.debug("Frame %s (assuming AR4.2) no PDU-TRIGGERINGS found", frame.name)


def process_ecu(ecu_elem, ea):
    # type: (_Element, Earxml) -> Ecu
    connectors = ea.get_child(ecu_elem, "CONNECTORS")
    # diag_address = ea.get_child(ecu_elem, "DIAGNOSTIC-ADDRESS")
    # diag_response = ea.get_child(ecu_elem, "RESPONSE-ADDRESSS")
    # TODO: use diag_address for frame-classification
    comm_connector = ea.get_child(connectors, "COMMUNICATION-CONNECTOR")
    if comm_connector is None:
        comm_connector = ea.get_child(connectors, "CAN-COMMUNICATION-CONNECTOR")
    # frames = ea.find_children_by_path(comm_connector, "ECU-COMM-PORT-INSTANCES/FRAME-PORT")
    nm_address = ea.get_child(comm_connector, "NM-ADDRESS")
    new_ecu = Ecu(ea.get_element_name(ecu_elem))
    if nm_address is not None:
        new_ecu.add_attribute("NWM-Stationsadresse", nm_address.text)
        new_ecu.add_attribute("NWM-Knoten", "ja")
    else:
        new_ecu.add_attribute("NWM-Stationsadresse", "0")
        new_ecu.add_attribute("NWM-Knoten", "nein")
    desc = ea.get_child(ecu_elem, "DESC", )
    l2 = ea.get_child(desc, "L-2")
    if l2 is not None:
        new_ecu.add_comment(l2.text)
    return new_ecu


def ecuc_extract_signal(signal_node, ea):
    # type: (_Element, Earxml) -> Signal
    """Extract signal from ECUc file."""
    attributes = ea.findall("DEFINITION-REF", signal_node)  # type: typing.Sequence[_Element]
    start_bit = None
    size = 0
    is_little = False
    # endianness = None
    # init_value = 0
    # signal_type = None
    # timeout = 0
    for attribute in attributes:
        if attribute.text.endswith("ComBitPosition"):
            start_bit = _parse_integer(attribute.getparent().find(".//" + ea.ns + "VALUE").text)
        if attribute.text.endswith("ComBitSize"):
            size = _parse_integer(attribute.getparent().find(".//" + ea.ns + "VALUE").text)
        if attribute.text.endswith("ComSignalEndianness"):
            endianness = attribute.getparent().find(".//" + ea.ns + "VALUE").text
            is_little = "LITTLE_ENDIAN" in endianness
        if attribute.text.endswith("ComSignalInitValue"):
            init_value = _parse_integer(attribute.getparent().find(".//" + ea.ns + "VALUE").text)
        if attribute.text.endswith("ComSignalType"):
            signal_type = attribute.getparent().find(".//" + ea.ns + "VALUE").text
        if attribute.text.endswith("ComTimeout"):
            timeout = _parse_integer(attribute.getparent().find(".//" + ea.ns + "VALUE").text)
    # TODO(#1107): start_bit stays None when ComBitPosition is missing and
    # Signal.get_startbit() crashes on None - fix semantics (0 default vs skip
    # signal) pending owner decision, see PR text
    return Signal(ea.get_element_name(signal_node), start_bit=start_bit, size=size,  # type: ignore[arg-type]
                            is_little_endian=is_little)


def extract_cm_from_ecuc(com_module, ea):
    # type: (_Element, Earxml) -> typing.Dict[str, CanMatrix]
    db = CanMatrix()
    definitions = ea.findall("DEFINITION-REF", com_module)
    for definition in definitions:
        if definition.text.endswith("ComIPdu"):
            container = definition.getparent()
            frame = Frame(ea.get_element_name(container))
            db.add_frame(frame)
            all_references = ea.get_children(container, "ECUC-REFERENCE-VALUE")
            for reference in all_references:
                value = ea.follow_ref(reference, "VALUE-REF")
                if value is not None:
                    signal_definition = value.find('./' + ea.ns + "DEFINITION-REF")
                    if signal_definition.text.endswith("ComSignal"):
                        signal = ecuc_extract_signal(value, ea)
                        frame.add_signal(signal)
    db.recalc_dlc(strategy="max")
    return {"": db}


def decode_ethernet_helper(ea, float_factory, generated_update_bits_init_to_1: bool):
    found_matrixes = {}
    nodes = {}  # type: typing.Dict[_Element, Ecu]

    socket_connetions = ea.findall("SOCKET-CONNECTION-IPDU-IDENTIFIER")
    pdu_triggering_header_id_map = {}

    for socket_connetion in socket_connetions:
        header_id = ea.get_child(socket_connetion, "HEADER-ID")
        ipdu_triggering = ea.follow_ref(socket_connetion, "PDU-TRIGGERING-REF")
        try:
            pdu_triggering_header_id_map[ipdu_triggering] = header_id.text
        except:
            pass

    ecs = ea.findall('ETHERNET-CLUSTER')
    for ec in ecs:
        baudrate_elem = ea.find("BAUDRATE", ec)
        physical_channels = ea.findall("ETHERNET-PHYSICAL-CHANNEL", ec)

        for pc in physical_channels:
            db = CanMatrix(type=matrix_class.SOMEIP)

            db.baudrate = _parse_integer(baudrate_elem.text) if baudrate_elem is not None else 0

            channel_name = ea.get_element_name(pc)

            vlan = ea.get_child(pc, "VLAN")
            vlan_tag = ea.get_child(vlan, "VLAN-IDENTIFIER")
            db.vlan = _parse_integer(vlan_tag.text) if vlan_tag is not None and vlan_tag.text else None

            found_matrixes[channel_name] = db

            for socket_connection_bundle in ea.findall("SOCKET-CONNECTION-BUNDLE", pc):
                # Get Server Endpoint Info
                server_port_ref = ea.follow_ref(socket_connection_bundle, "SERVER-PORT-REF")
                server_port = ea.find("PORT-NUMBER", server_port_ref)

                server_app_endpoint = ea.get_child(server_port_ref, "APPLICATION-ENDPOINT")
                server_endpoint_ref = ea.follow_ref(server_app_endpoint, "NETWORK-ENDPOINT-REF")

                server_ipv4 = ea.find("IPV-4-ADDRESS", server_endpoint_ref)
                server_ipv6 = ea.find("IPV-6-ADDRESS", server_endpoint_ref)

                # Get Client Endpoint Info
                socket_connections = ea.get_children(socket_connection_bundle, "SOCKET-CONNECTION")
                for socket_connection in socket_connections:
                    client_port_ref = ea.follow_ref(socket_connection, "CLIENT-PORT-REF")
                    client_port = ea.find("PORT-NUMBER", client_port_ref)

                    client_app_endpoint = ea.get_child(client_port_ref, "APPLICATION-ENDPOINT")
                    client_endpoint_ref = ea.follow_ref(client_app_endpoint, "NETWORK-ENDPOINT-REF")

                    client_ipv4 = ea.find("IPV-4-ADDRESS", client_endpoint_ref)
                    client_ipv6 = ea.find("IPV-6-ADDRESS", client_endpoint_ref)
                    ttl = ea.find("TTL", client_endpoint_ref)

                    get_text = lambda el: el.text if el is not None else None
                    get_int = lambda el: _parse_integer(el.text) if el is not None else 0

                    endpoint = Endpoint(
                        server_ipv4=get_text(server_ipv4),
                        server_ipv6=get_text(server_ipv6),
                        server_port=get_int(server_port),
                        client_ipv4=get_text(client_ipv4),
                        client_ipv6=get_text(client_ipv6),
                        client_port=get_int(client_port),
                        ttl=get_int(ttl)
                    )

                    pdus = ea.get_child(socket_connection, "PDUS")
                    for scii in ea.findall("SOCKET-CONNECTION-IPDU-IDENTIFIER", pdus):

                        header_id = ea.get_child(scii, "HEADER-ID")
                        ipdu_triggering = ea.follow_ref(scii, "PDU-TRIGGERING-REF")

                        # Maybe Here can use a more efficent way
                        ipdu_receivers_refs = ea.get_children(ipdu_triggering, "I-PDU-PORT-REFS")
                        ipdu_receivers = [ea.follow_ref(receiver, "I-PDU-PORT-REF") for receiver in ipdu_receivers_refs]
                        for receiver in ipdu_receivers:
                            comm_direction = ea.get_child(receiver, "COMMUNICATION-DIRECTION")
                            ecu_elem = ea.get_ecu_instance(element=comm_direction)
                            if ecu_elem is not None:
                                if ecu_elem in nodes:
                                    ecu = nodes[ecu_elem]
                                else:
                                    ecu = process_ecu(ecu_elem, ea)
                                    nodes[ecu_elem] = ecu
                                # db.add_ecu(ecu)

                        ipdu = ea.follow_ref(ipdu_triggering, "I-PDU-REF")

                        # Size
                        ipdu_length = _parse_integer(ea.get_child(ipdu, "LENGTH").text)

                        # Cycle-Time
                        timing_spec = ea.get_child(ipdu, "I-PDU-TIMING-SPECIFICATION")
                        if timing_spec is None:
                            timing_spec = ea.get_child(ipdu, "I-PDU-TIMING-SPECIFICATIONS")
                        cyclic_timing = ea.get_child(timing_spec, "CYCLIC-TIMING")
                        time_period = ea.get_child(cyclic_timing, "TIME-PERIOD")
                        value = ea.get_child(time_period, "VALUE")
                        cycle_time = 0
                        if value is not None:
                            cycle_time = int(float_factory(value.text) * 1000)

                        # print(ipdu.tag)
                        # if ipdu is not None and 'SECURED-I-PDU' in ipdu.tag:
                        #     print("get IN?")
                        #     payload = ea.follow_ref(ipdu, "PAYLOAD-REF")
                        #     if payload is None:
                        #         logger.error("SecuredIPdu %r is missing Payload", ea.get_short_name(ipdu))
                        #         continue
                        #     ipdu = ea.follow_ref(payload, "I-PDU-REF")
                        #     if ipdu is None:
                        #         logger.error("PduTriggering %r is missing IPdu", ea.get_short_name(payload))
                        #         continue

                        ipdu_name = ea.get_element_name(ipdu)
                        logger.info("ETH PDU " + ipdu_name + " found")
                        target_frame = Frame(name=ipdu_name, cycle_time=cycle_time, size=ipdu_length, endpoints=endpoint)  # type: ignore[arg-type]  # TODO(#1107): single Endpoint passed where a sequence is annotated; Frame.endpoints is never read anywhere - single vs [endpoint] intent pending owner decision, see PR text

                        try:
                            target_frame.header_id = _parse_integer(header_id.text)
                        except:
                            try:
                                target_frame.header_id = _parse_integer(pdu_triggering_header_id_map[ipdu_triggering])
                            except:
                                pass

                        # In Case Neither transmitter Nor receiver
                        if comm_direction.text == "OUT":
                            target_frame.add_transmitter(ecu.name)
                        elif comm_direction.text == "IN":
                            target_frame.add_receiver(ecu.name)
                        else:
                            pass

                        pdu_sig_mapping = ea.findall("I-SIGNAL-TO-I-PDU-MAPPING", ipdu)

                        get_signals(pdu_sig_mapping, target_frame, ea, None, float_factory,
                                    generated_update_bits_init_to_1=generated_update_bits_init_to_1)
                        # target_frame.update_receiver() # It will make transmitter and receiver worse
                        db.add_frame(target_frame)

    return found_matrixes


def decode_flexray_helper(ea, float_factory, generated_update_bits_init_to_1: bool):
    found_matrixes = {}
    fcs = ea.findall('FLEXRAY-CLUSTER')
    frame_counter = 0

    for fc in fcs:
        physical_channels = ea.findall("FLEXRAY-PHYSICAL-CHANNEL", fc)
        for pc in physical_channels:
            db = CanMatrix()
            # FlexRay specifics have no place in the CanMatrix/Frame model; they are
            # attached as deliberate dynamic attributes (setattr keeps this honest
            # for mypy without type: ignore)
            setattr(db, "is_flexray", True)
            db.add_signal_defines("LongName", 'STRING')
            channel_name = ea.get_element_name(pc)
            found_matrixes[channel_name] = db

            frames = ea.findall("FLEXRAY-FRAME-TRIGGERING", pc)
            for frame_element in frames:
                frame_counter += 1
                slot_id = _parse_integer(ea.get_child(frame_element, "SLOT-ID").text)
                base_cycle = ea.get_child(frame_element, "BASE-CYCLE").text
                ipdu_triggerings = ea.get_children(frame_element, "I-PDU-TRIGGERING")
                frame_repetition_cycle = ea.find_children_by_path(frame_element, "CYCLE-REPETITION/CYCLE-REPETITION")[
                    0].text
                network_endpoints = pc.findall('.//' + ea.ns + "NETWORK-ENDPOINT")
                frame_size = _parse_integer(ea.find_children_by_path(frame_element, "FRAME/FRAME-LENGTH")[0].text)
                frame = Frame(size=frame_size, arbitration_id=frame_counter)
                setattr(frame, "slot_id", slot_id)
                setattr(frame, "base_cycle", base_cycle)
                setattr(frame, "repitition_cycle", frame_repetition_cycle.replace("CYCLE-REPETITION-", ""))
                db.add_frame(frame)
                for ipdu_triggering in ipdu_triggerings:
                    ipdu_triggering_name = ea.get_element_name(ipdu_triggering)
                    ipdu = ea.get_child(ipdu_triggering, "I-PDU")
                    pdu_type = ea.get_child(ipdu_triggering, "I-PDU-REF").attrib["DEST"]
                    ipdu_length = _parse_integer(ea.get_child(ipdu, "LENGTH").text)
                    pdu_port_type = ea.get_child(ipdu_triggering, "I-PDU-PORT-REF").attrib["DEST"]
                    ipdu_name = ea.get_element_name(ipdu)
                    target_pdu = Pdu(name=ipdu_name, size=ipdu_length,
                                               triggering_name=ipdu_triggering_name, pdu_type=pdu_type,
                                               port_type=pdu_port_type)
                    pdu_sig_mapping = ea.get_children(ipdu, "I-SIGNAL-TO-I-PDU-MAPPING")
                    get_signals(pdu_sig_mapping, target_pdu, ea, None, float_factory,
                                generated_update_bits_init_to_1=generated_update_bits_init_to_1)
                    frame.add_pdu(target_pdu)
    return found_matrixes


def decode_can_helper(ea, float_factory, ignore_cluster_info, generated_update_bits_init_to_1: bool):
    found_matrixes = {}
    if ignore_cluster_info is True:
        ccs = [lxml.etree.Element("ignoreClusterInfo")]  # type: typing.Sequence[_Element]
    else:
        ccs = ea.findall('CAN-CLUSTER') + ea.findall('J-1939-CLUSTER')

    headers_are_littleendian = containters_are_little_endian(ea)
    nodes = {}  # type: typing.Dict[_Element, Ecu]

    for cc in ccs:  # type: _Element
        db = CanMatrix()
        # Defines not jet imported...
        db.add_ecu_defines("NWM-Stationsadresse", 'HEX 0 63')
        db.add_ecu_defines("NWM-Knoten", 'ENUM  "nein","ja"')
        db.add_signal_defines("LongName", 'STRING')
        db.add_signal_defines("CompuMethodName", 'STRING')
        db.add_signal_defines("ISignalName", 'STRING')
        db.add_signal_defines("SysSignalName", 'STRING')
        db.add_frame_defines("GenMsgDelayTime", 'INT 0 65535')
        db.add_frame_defines("GenMsgNrOfRepetitions", 'INT 0 65535')
        db.add_frame_defines("GenMsgStartValue", 'STRING')
        db.add_frame_defines("FrameTriggeringName", 'STRING')
        db.add_frame_defines("PduName", 'STRING')
        db.add_frame_defines("GenMsgStartDelayTime", 'INT 0 65535')

        db.add_frame_defines(
            "GenMsgSendType",
            'ENUM  "cyclicX","spontanX","cyclicIfActiveX","spontanWithDelay","cyclicAndSpontanX","cyclicAndSpontanWithDelay","spontanWithRepitition","cyclicIfActiveAndSpontanWD","cyclicIfActiveFast","cyclicWithRepeatOnDemand","none"')

        if ignore_cluster_info is True:
            can_frame_trig = ea.findall('CAN-FRAME-TRIGGERING')
            bus_name = ""
        else:
            speed = ea.get_child(cc, "SPEED")
            baudrate_elem = ea.find("BAUDRATE", cc)
            fd_baudrate_elem = ea.find("CAN-FD-BAUDRATE", cc)

            logger.debug("Busname: " + ea.get_element_name(cc))
            bus_name = ea.get_element_name(cc)

            if speed is not None:
                db.baudrate = _parse_integer(speed.text)
            elif baudrate_elem is not None:
                db.baudrate = _parse_integer(baudrate_elem.text)

            logger.debug("Baudrate: " + str(db.baudrate))
            if fd_baudrate_elem is not None:
                db.fd_baudrate = _parse_integer(fd_baudrate_elem.text)

            can_frame_trig = ea.selector(cc, "/CAN-PHYSICAL-CHANNEL//CAN-FRAME-TRIGGERING")
            if len(can_frame_trig) == 0:
                # AUTOSAR 3.x uses the generic PHYSICAL-CHANNEL instead of CAN-PHYSICAL-CHANNEL (#813)
                can_frame_trig = ea.selector(cc, "/PHYSICAL-CHANNEL//CAN-FRAME-TRIGGERING")

        multiplex_translation = {}  # type: typing.Dict[str, str]
        for frameTrig in can_frame_trig:  # type: _Element
            frame = get_frame(frameTrig, ea, multiplex_translation, float_factory, headers_are_littleendian,
                              generated_update_bits_init_to_1)
            if frame is not None:
                frame.is_j1939 = "J-1939" in cc.tag

                comm_directions = ea.selector(frameTrig, ">>FRAME-PORT-REF/COMMUNICATION-DIRECTION")
                for comm_direction in comm_directions:
                    ecu_elem = ea.get_ecu_instance(element=comm_direction)
                    if ecu_elem is not None:
                        if ecu_elem in nodes:
                            ecu = nodes[ecu_elem]
                        else:
                            ecu = process_ecu(ecu_elem, ea)
                            nodes[ecu_elem] = ecu

                        # In Case Neither transmitter Nor receiver
                        if comm_direction.text == "OUT":
                            frame.add_transmitter(ecu.name)
                        elif comm_direction.text == "IN":
                            frame.add_receiver(ecu.name)
                        else:
                            pass
                        db.add_ecu(ecu)
                db.add_frame(frame)
        for frame in db.frames:
            if frame.is_pdu_container:
                continue
            sig_value_hash = dict()
            for sig in frame.signals:
                sig.receivers = list(set(frame.receivers).intersection(sig.receivers))
                try:
                    sig_value_hash[sig.name] = sig.phys2raw()
                except AttributeError:
                    sig_value_hash[sig.name] = 0
            frame_data = frame.encode(sig_value_hash)
            frame.add_attribute("GenMsgStartValue", "".join(["%02x" % x for x in frame_data]))
            # frame.update_receiver()
        found_matrixes[bus_name] = db

    return found_matrixes


def get_frames_nb(ea):
    # type (Earxml) -> int
    frames = ea.findall('CAN-FRAME')  # AR4.2
    if frames is None:
        frames = ea.findall('FRAME')  # AR4.1
    if frames is None:
        return 0
    return len(frames)


def get_can_trigger_nb(ea):
    # type (Earxml) -> int
    can_triggers = ea.findall('CAN-FRAME-TRIGGERING')
    if can_triggers is None:
        return 0
    return len(can_triggers)


def get_sig_pdu_map_nb(ea):
    # type (Earxml) -> int
    sig_pdu_map = ea.findall('SIGNAL-TO-PDU-MAPPINGS')
    if sig_pdu_map is None:
        return 0
    return len(sig_pdu_map)


def get_sig_ipdu_nb(ea):
    # type (Earxml) -> int
    sig_ipdu = ea.findall('I-SIGNAL-TO-I-PDU-MAPPING')
    if sig_ipdu is None:
        return 0
    return len(sig_ipdu)


def load(file, **options):
    # type: (typing.IO, **typing.Any) -> typing.Dict[str, CanMatrix]

    global frames_cache
    frames_cache = {}

    float_factory = FloatFactory.get_float_factory()  # type: typing.Callable
    ignore_cluster_info = options.get("arxmlIgnoreClusterInfo", False)

    decode_ethernet = options.get("decode_ethernet", False)
    decode_flexray = options.get("decode_flexray", False)

    preferred_languages = options.get("preferred_languages", "EN,DE").split(",")
    preferred_languages.append("FOR-ALL")
    logger.debug(f"preferred_languages: {preferred_languages}")

    generated_update_bits_init_to_1: bool = options.get('update_bit_init_1', False)

    result = {}
    logger.debug("Read arxml ...")

    ea = Earxml(preferred_languages = preferred_languages)
    ea.open(file)

    com_module = ea.get_short_name_path("/ActiveEcuC/Com")

    if com_module is not None and len(com_module) > 0:
        logger.info("seems to be a ECUC arxml. Very limited support for extracting canmatrix.")
        return extract_cm_from_ecuc(com_module, ea)

    logger.debug("%d frames in arxml...", get_frames_nb(ea))
    logger.debug("%d can-frame-triggering in arxml...", get_can_trigger_nb(ea))

    logger.debug("%d SIGNAL-TO-PDU-MAPPINGS in arxml...", get_sig_pdu_map_nb(ea))

    logger.debug("%d I-SIGNAL-TO-I-PDU-MAPPING in arxml...", get_sig_ipdu_nb(ea))

    if decode_ethernet:
        result.update(decode_ethernet_helper(ea, float_factory, generated_update_bits_init_to_1))

    if decode_flexray:
        result.update(decode_flexray_helper(ea, float_factory, generated_update_bits_init_to_1))

    result.update(decode_can_helper(ea, float_factory, ignore_cluster_info, generated_update_bits_init_to_1))

    result = canmatrix.cancluster.CanCluster(result)

    def get_cluster_for_triggering(triggering):
        while triggering != ea.root:
            if triggering.tag.endswith("-CLUSTER"):
                return triggering
            triggering = triggering.getparent()

    def get_ecu_for_triggering(triggering):
        phys_channel = None
        while triggering != ea.root:
            if triggering.tag.endswith("-CHANNEL"):
                phys_channel =  triggering
                break
            triggering = triggering.getparent()

        if phys_channel is not None:
            ecu_name = ""
            channel = ea.selector(phys_channel, ">COMMUNICATION-CONNECTOR-REF")
            if len(channel) == 0:
                return ""
            ecu_instance = ea.get_parent_with_name(channel[0], "ECU-INSTANCE")
            if ecu_instance is not None:
                ecu_name = ea.get_short_name(ecu_instance)
            return ecu_name
        return ""


    pdu_gateway_mappings = []
    for pdu_mapping in ea.selector(ea.root, "//I-PDU-MAPPING"):
        source_triggering = ea.selector(pdu_mapping, ">SOURCE-I-PDU-REF")
        target_triggering = ea.selector(pdu_mapping, ">TARGET-I-PDU-REF")
        if len(source_triggering) == 0 or len(target_triggering) == 0:
            continue
        source_pdu = ea.selector(source_triggering[0], "/I-PDU-REF")
        target_pdu = ea.selector(target_triggering[0], "/I-PDU-REF")

        if len(source_pdu) == 0 or len(target_pdu) == 0:
            continue
        source_cluster_name = ea.get_short_name_path_of_element(get_cluster_for_triggering(source_triggering[0]))
        target_cluster_name = ea.get_short_name_path_of_element(get_cluster_for_triggering(target_triggering[0]))
        ecu = get_ecu_for_triggering(source_triggering[0])
        source_type = ""
        target_type = ""
        if "DEST" in source_pdu[0].attrib:
            source_type = source_pdu[0].attrib["DEST"]
        if "DEST" in target_pdu[0].attrib:
            target_type = target_pdu[0].attrib["DEST"]

        mapping_info = {"ecu": ecu, "source": source_pdu[0].text, "source_cluster": source_cluster_name,
                        "target": target_pdu[0].text, "target_cluster": target_cluster_name,
                        "target_type": target_type, "source_type": source_type}

        pdu_gateway_mappings.append(mapping_info)

    result.pdu_gateway(pdu_gateway_mappings)

    signal_gateway_mappings = []
    for signal_mapping in ea.selector(ea.root, "//I-SIGNAL-MAPPING"):
        source_triggering = ea.selector(signal_mapping, ">SOURCE-SIGNAL-REF")
        target_triggering = ea.selector(signal_mapping, ">TARGET-SIGNAL-REF")
        if len(source_triggering) == 0 or len(target_triggering) == 0:
            continue
        source_signal = ea.selector(source_triggering[0], "/I-SIGNAL-REF")
        target_signal = ea.selector(target_triggering[0], "/I-SIGNAL-REF")
        if len(source_signal) == 0 or len(target_signal) == 0:
            continue

        source_cluster_name = ea.get_short_name_path_of_element(get_cluster_for_triggering(source_triggering[0]))
        target_cluster_name = ea.get_short_name_path_of_element(get_cluster_for_triggering(target_triggering[0]))
        ecu = get_ecu_for_triggering(source_triggering[0])
        source_type = ""
        target_type = ""
        if "DEST" in source_signal[0].attrib:
            source_type = source_signal[0].attrib["DEST"]
        if "DEST" in target_signal[0].attrib:
            target_type = source_signal[0].attrib["DEST"]
        mapping_info = {"ecu": ecu, "source": source_signal[0].text, "source_cluster": source_cluster_name,
                        "target": target_signal[0].text, "target_cluster": target_cluster_name,
                        "source_type": source_type, "target_type": target_type}

        signal_gateway_mappings.append(mapping_info)
    result.signal_gateway(signal_gateway_mappings)

    return result
