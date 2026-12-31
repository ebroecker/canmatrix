# -*- coding: utf-8 -*-
from builtins import *
import logging
import pkgutil
import typing

import attr
import importlib.resources

import canmatrix.formats

from canmatrix.ArbitrationId import ArbitrationId

logger = logging.getLogger(__name__)

# transport protocol PGNs (PDU1 format, so the destination byte is not part of the PGN)
TP_CM_PGN = ArbitrationId.from_pgn(0xECFF).pgn  # type: int
TP_DT_PGN = ArbitrationId.from_pgn(0xEBFF).pgn  # type: int
ADDRESS_CLAIMED_PGN = ArbitrationId.from_pgn(0xEEFF).pgn  # type: int


def _read_j1939_dbc():  # type: () -> bytes
    """Read the bundled j1939.dbc as package data, without __file__ handling."""
    if hasattr(importlib.resources, "files"):  # Python >= 3.9
        return importlib.resources.files("canmatrix").joinpath("j1939.dbc").read_bytes()
    # Python 3.8 fallback (requires-python is >=3.8); pkgutil.get_data works on all versions
    data = pkgutil.get_data("canmatrix", "j1939.dbc")
    if data is None:
        raise FileNotFoundError("j1939.dbc package data of canmatrix not found")
    return data


@attr.s
class j1939_decoder(object):
    """Decode J1939 messages.

    The bundled j1939.dbc is loaded lazily on the first decode() call, so
    importing this module performs no file access. BAM reassembly state is
    kept per (source address, PGN), so concurrent BAM transfers from
    different sources do not mix.
    """

    _j1939_db = attr.ib(init=False, default=None)  # type: typing.Optional[canmatrix.CanMatrix]
    _bam_streams = attr.ib(init=False, factory=dict)  # type: typing.Dict[typing.Tuple[int, int], typing.Dict[str, typing.Any]]

    @property
    def j1939_db(self):  # type: () -> canmatrix.CanMatrix
        """Matrix from the bundled j1939.dbc, loaded on first access."""
        db = self._j1939_db
        if db is None:
            try:
                dbc_bytes = _read_j1939_dbc()
            except (FileNotFoundError, ModuleNotFoundError) as error:
                raise RuntimeError(
                    "could not read the bundled j1939.dbc package data; "
                    "reinstall canmatrix with its package data included") from error
            db = canmatrix.formats.loads_flat(dbc_bytes.decode("utf8"), import_type="dbc", dbcImportEncoding="utf8")
            if db is None:
                raise RuntimeError("the bundled j1939.dbc could not be parsed")
            self._j1939_db = db
        return db

    def _bam_stream_for(self, source):  # type: (int) -> typing.Optional[typing.Tuple[typing.Tuple[int, int], typing.Dict[str, typing.Any]]]
        """Find the BAM stream a TP.DT frame belongs to.

        TP.DT frames carry no PGN, only the source address; if several streams
        share one source the most recently announced one is used and logged.
        """
        candidates = [item for item in self._bam_streams.items() if item[0][0] == source]
        if len(candidates) > 1:
            logger.warning(
                "TP.DT from source 0x%02x matches %d active BAM streams; using the most recently announced",
                source, len(candidates))
        return candidates[-1] if candidates else None

    def decode(self, arbitration_id, can_data, matrix=None):
        # type: (ArbitrationId, bytes, typing.Optional[canmatrix.CanMatrix]) -> typing.Union[typing.Tuple[str, typing.Mapping[str, typing.Any]], str]
        """Decode one CAN frame, returns a (description, signals) tuple."""
        if matrix is not None:
            frame = matrix.frame_by_pgn(arbitration_id.pgn)
        else:
            frame = None
        if frame is not None:
            return ("regular " + frame.name, frame.decode(can_data))

        known_frame = self.j1939_db.frame_by_pgn(arbitration_id.pgn)
        if known_frame is not None:
            return ("J1939 known: " + known_frame.name, self.j1939_db.decode(arbitration_id, can_data))

        if arbitration_id.pgn == TP_CM_PGN and can_data[0] == 32:
            # BAM detected: announce a new reassembly stream
            length = (int(can_data[2]) << 8) + int(can_data[1])
            transfered_pgn = (int(can_data[7]) << 16) + (int(can_data[6]) << 8) + int(can_data[5])
            key = (arbitration_id.j1939_source, transfered_pgn)
            if key in self._bam_streams:
                logger.warning(
                    "BAM for PGN 0x%04x from source 0x%02x announced twice; restarting the stream",
                    key[1], key[0])
            self._bam_streams[key] = {
                "data": bytearray(),
                "bytes_left": length,
                "length": length,
                "count_succesive_frames": int(can_data[3]),
            }
            return ("BAM          ", {})

        elif arbitration_id.pgn == TP_CM_PGN and can_data[0] == 16:
            # RTS detected
            length = (int(can_data[2]) << 8) + int(can_data[1])
            count_of_packets = int(can_data[3])
            transfered_pgn = (int(can_data[7]) << 16) + (int(can_data[6]) << 8) + int(can_data[5])
            logger.debug("RTS for PGN 0x%04x (%d bytes in %d packets) not yet implemented",
                         transfered_pgn, length, count_of_packets)
            return "ERROR - decoding RTS not yet implemented"

        elif arbitration_id.pgn == TP_CM_PGN and can_data[0] == 17:
            # CTS detected
            transfered_pgn = (int(can_data[7]) << 16) + (int(can_data[6]) << 8) + int(can_data[5])
            logger.debug("CTS for PGN 0x%04x not yet implemented", transfered_pgn)
            return "ERROR - decoding CTS not yet implemented"

        elif arbitration_id.pgn == TP_CM_PGN and can_data[0] == 19:
            # ACK detected
            transfered_pgn = (int(can_data[7]) << 16) + (int(can_data[6]) << 8) + int(can_data[5])
            logger.debug("ACK for PGN 0x%04x not yet implemented", transfered_pgn)
            return "ERROR - decoding ACK not yet implemented"

        elif arbitration_id.pgn == TP_CM_PGN and can_data[0] == 255:
            # Connection Abort
            transfered_pgn = (int(can_data[7]) << 16) + (int(can_data[6]) << 8) + int(can_data[5])
            logger.debug("Connection abort for PGN 0x%04x (reason %d) not yet implemented",
                         transfered_pgn, can_data[1])
            return "ERROR - decoding Connection Abort not yet implemented"

        elif arbitration_id.pgn == ADDRESS_CLAIMED_PGN:
            # Address Claimed
            return "ERROR - address claim detected not yet implemented"

        elif arbitration_id.pgn == TP_DT_PGN:
            # transfer data; TP.DT carries no PGN, match the stream by source address
            found = self._bam_stream_for(arbitration_id.j1939_source)
            if found is None:
                logger.warning("TP.DT from source 0x%02x without an active BAM stream",
                               arbitration_id.j1939_source)
                return "ERROR - TP.DT without active BAM stream"
            key, stream = found
            bytes_left = stream["bytes_left"]
            stream["data"] += can_data[1:1 + min(7, bytes_left)]
            stream["bytes_left"] = max(bytes_left - 7, 0)
            stream["count_succesive_frames"] -= 1

            if stream["bytes_left"] == 0:
                # last data block: decode and clean up the stream
                del self._bam_streams[key]
                data = bytes(stream["data"])
                if len(data) != stream["length"]:
                    logger.warning(
                        "BAM for PGN 0x%04x from source 0x%02x completed with %d of %d announced bytes",
                        key[1], key[0], len(data), stream["length"])
                if matrix is not None:
                    frame = matrix.frame_by_pgn(key[1])
                    if frame is not None:
                        return ("BAM last data", frame.decode(data))
                return ("BAM last data", {})
            else:
                if stream["count_succesive_frames"] <= 0:
                    logger.warning(
                        "BAM for PGN 0x%04x from source 0x%02x ran out of announced frames with %d bytes left",
                        key[1], key[0], stream["bytes_left"])
                return ("BAM data     ", {})
        return ("", {})
