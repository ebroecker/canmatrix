import typing

import ldfparser
# import canmatrix
import ldfparser.encoding

from canmatrix.Frame import Frame
from canmatrix.Signal import Signal
from canmatrix._canmatrix import CanMatrix


def load(f, **options):  # type: (typing.IO, **typing.Any) -> CanMatrix
    ldf = ldfparser.parse_ldf(path=f.name)  # using f.name is not nice, but works

    db = CanMatrix()
    db.baudrate = ldf.get_baudrate()

    for lin_frame in ldf.frames:
        cm_frame = Frame()
        cm_frame.name = lin_frame.name
        cm_frame.arbitration_id = cm_frame.arbitration_id.from_compound_integer(lin_frame.frame_id)
        cm_frame.add_transmitter(lin_frame.publisher.name)
        cm_frame.size = lin_frame.length

        for mapping in lin_frame.signal_map:
            lin_signal = mapping[1]
            cm_signal = Signal(name=lin_signal.name, size=lin_signal.width, is_signed=False)
            if lin_signal.name in ldf.converters:
                for converter in ldf.converters[lin_signal.name]._converters:
                    if isinstance(converter, ldfparser.encoding.LogicalValue):
                        cm_signal.add_values(converter.phy_value, converter.info)
                    if isinstance(converter, ldfparser.encoding.PhysicalValue):
                        cm_signal.scale_ranges.append({
                            "min" : converter.phy_min, 
                            "max" : converter.phy_max,
                            "factor" : converter.scale,
                            "offset" : converter.offset,
                            "unit" : converter.unit})
                        cm_signal.offset = cm_signal.float_factory(str(converter.offset))
                        cm_signal.factor = cm_signal.float_factory(str(converter.scale))
                        cm_signal.unit = converter.unit
                        # LDF files contain the raw limits
                        limits = [cm_signal.raw2phys(limit) for limit in (converter.phy_min, converter.phy_max)]
                        cm_signal.min = min(limits)
                        cm_signal.max = max(limits)

            init_value = lin_signal.init_value
            if isinstance(init_value, list):
                # byte array, the first byte is sent first
                init_value = int.from_bytes(bytes(init_value), "little")
            cm_signal.initial_value = cm_signal.raw2phys(init_value)
            for subscriber in lin_signal.subscribers:
                cm_signal.add_receiver(subscriber.name)
            cm_signal.start_bit = mapping[0]
            cm_frame.add_signal(cm_signal)
        db.add_frame(cm_frame)
    return db
