# -*- coding: utf-8 -*-

import importlib
import logging
import os
import sys
import typing
from builtins import str
from io import BytesIO

from canmatrix._canmatrix import CanMatrix
from canmatrix.FloatFactory import FloatFactory
from canmatrix.exceptions import UnsupportedMultiplexError
import canmatrix.cancluster

logger = logging.getLogger(__name__)
moduleList = ["arxml", "csv", "dbc", "dbf", "json", "ldf",
              "kcd", "fibex", "sym", "xls", "xlsx", "yaml", "scapy", "wireshark", "odx", "eds"]

loadedFormats = []
supportedFormats = {}  # type: typing.MutableMapping[str, typing.MutableSequence[str]]
extensionMapping = {}

for module in moduleList:
    try:
        importlib.import_module("canmatrix.formats." + module)
        loadedFormats.append(module)
    except ImportError:
        logger.debug("%s is not supported", module)

for loadedModule in loadedFormats:
    supportedFormats[loadedModule] = []
    moduleInstance = sys.modules["canmatrix.formats." + loadedModule]
    if "load" in dir(moduleInstance):
        supportedFormats[loadedModule].append("load")
    if "dump" in dir(moduleInstance):
        supportedFormats[loadedModule].append("dump")
    if "clusterImporter" in dir(moduleInstance):
        supportedFormats[loadedModule].append("clusterImporter")
    if "clusterExporter" in dir(moduleInstance):
        supportedFormats[loadedModule].append("clusterExporter")
    if "extension" in dir(moduleInstance):
        supportedFormats[loadedModule].append("extension")
        extensionMapping[loadedModule] = moduleInstance.extension  # type: ignore
    else:
        extensionMapping[loadedModule] = loadedModule


def loads(string, import_type=None, key="", encoding="utf-8", **options):
    # type: (typing.Union[bytes,str], typing.Optional[str], str, str, **typing.Any) -> typing.Union[typing.Dict[str, canmatrix.CanMatrix], None]
    bytes_str = string.encode(encoding=encoding) if isinstance(string, str) else string
    file_object = BytesIO(bytes_str)
    # loads() has no format auto-detection (unlike loadp); every caller passes
    # import_type -- None would fail inside load() today (latent, unchanged here)
    return load(file_object, typing.cast(str, import_type), key, **options)


def loads_flat(string, import_type=None, key="", **options):
    # type: (str, typing.Optional[str], str, **typing.Any) -> typing.Union[canmatrix.CanMatrix, None]
    dbs = loads(string, import_type, key, **options)
    return dbs.popitem()[1] if dbs else None


def loadp(path, import_type=None, key="", **options):
    # type: (typing.Union[str, bytes, os.PathLike], typing.Optional[str], str, **typing.Any) -> typing.Union[typing.Dict[str, canmatrix.CanMatrix], None]
    path = os.fsdecode(path)
    with open(path, "rb") as fileObject:
        if not import_type:
            for supportedImportType, extension in extensionMapping.items():
                if path.lower().endswith(extension) and "load" in supportedFormats[supportedImportType]:
                    import_type = supportedImportType
                    break

        if import_type:
            return load(fileObject, import_type, key, **options)
        else:
            logger.error("This file format is not supported for reading")
            return None


def loadp_flat(path, import_type=None, key="", **options):
    # type: (typing.Union[str, bytes, os.PathLike], typing.Optional[str], str, **typing.Any) -> typing.Union[canmatrix.CanMatrix, None]
    dbs = loadp(path, import_type, key, **options)
    return dbs.popitem()[1] if dbs else None


def load(file_object, import_type, key="", **options):
    # type: (typing.BinaryIO, str, str, **typing.Any) -> typing.Union[typing.Dict[str, canmatrix.CanMatrix], None]
    dbs = {}  # type: typing.Dict[str, canmatrix.CanMatrix]
    module_instance = sys.modules["canmatrix.formats." + import_type]
    _float_factory = options.get('float_factory', None)
    if _float_factory is not None:
        # if we got a float-factory: set it here to the FloatFactory-helper
        FloatFactory.set_float_factory(_float_factory)
    if "clusterImporter" in supportedFormats[import_type]:
        dbs = module_instance.load(file_object, **options)  # type: ignore
    else:
        dbs[key] = module_instance.load(file_object, **options)  # type: ignore
    return dbs


def load_flat(file_object, import_type, key="", **options):
    # type: (typing.BinaryIO, str, str, **typing.Any) -> typing.Union[canmatrix.CanMatrix, None]
    dbs = load(file_object, import_type, key, **options)
    return dbs.popitem()[1] if dbs else None


def _validate_multiplex_export(can_matrix_or_cluster, export_type, options):
    matrices = (
        [can_matrix_or_cluster]
        if isinstance(can_matrix_or_cluster, CanMatrix)
        else can_matrix_or_cluster.values()
    )
    lossless_formats = {"dbc", "json", "yaml", "arxml"}
    for db in matrices:
        for frame in db.frames:
            roots = [
                signal for signal in frame.signals
                if signal.is_multiplexer
                and not signal.get_multiplexer_conditions()
                and signal.mux_val is None
            ]
            conditions = [
                condition
                for signal in frame.signals
                for condition in signal.get_multiplexer_conditions()
            ]
            advanced = (
                frame.is_complex_multiplexed
                or len(roots) > 1
                or any(
                    signal.is_multiplexer and signal.get_multiplexer_conditions()
                    for signal in frame.signals
                )
                or any(len(signal.get_multiplexer_conditions()) > 1 for signal in frame.signals)
                or any(not condition.value_ranges for condition in conditions)
                or any(
                    len(condition.value_ranges) != 1
                    or condition.value_ranges[0][0] != condition.value_ranges[0][1]
                    for condition in conditions
                    if condition.value_ranges
                )
            )
            if advanced and export_type not in lossless_formats:
                raise UnsupportedMultiplexError(
                    "Format {} cannot represent the multiplexing of frame {} without loss".format(
                        export_type, frame.name))
            has_multiplexing = bool(roots or conditions) or any(
                signal.mux_val is not None for signal in frame.signals)
            if (
                has_multiplexing
                and export_type == "json"
                and options.get("jsonExportCanard", False)
            ):
                raise UnsupportedMultiplexError(
                    "Canard JSON cannot represent the multiplexing of frame {}".format(frame.name))


def dump(can_matrix_or_cluster, file_object, export_type, **options):
    # type: (typing.Union[canmatrix.CanMatrix, typing.Mapping[str, canmatrix.CanMatrix]], typing.IO, str, **typing.Any) -> None
    _validate_multiplex_export(can_matrix_or_cluster, export_type, options)
    module_instance = sys.modules["canmatrix.formats." + export_type]
    if isinstance(can_matrix_or_cluster, CanMatrix):
        if "clusterExporter" in supportedFormats[export_type]:
            # these exporters take a cluster: a single matrix is a cluster of one
            can_matrix_or_cluster = {"": can_matrix_or_cluster}
        module_instance.dump(can_matrix_or_cluster, file_object, **options)  # type: ignore
    elif "clusterExporter" in supportedFormats[export_type]:
        module_instance.dump(can_matrix_or_cluster, file_object, **options)  # type: ignore


def dumpp(can_cluster, path, export_type=None, **options):
    # type: (typing.Mapping[str, canmatrix.CanMatrix], typing.Union[str, bytes, os.PathLike], typing.Optional[str], **typing.Any) -> None
    path = os.fsdecode(path)
    if not export_type:
        for key, extension in extensionMapping.items():
            if path.lower().endswith("." + extension) and "dump" in supportedFormats[key]:
                export_type = key
                break
    if export_type:
        if "clusterExporter" in supportedFormats[export_type]:
            file_object = open(path, "wb")  # type: typing.IO
            dump(can_cluster, file_object, export_type, **options)
        else:
            for name in can_cluster:
                if len(name) > 0:
                    (file_path, ext) = os.path.splitext(path)
                    outfile = file_path + "_" + name + ext
                else:
                    outfile = path
                db = can_cluster[name]
                file_object = open(outfile, "wb")
                dump(db, file_object, export_type, **options)
                file_object.close()
    else:
        logger.error("This file format is not supported for writing")
