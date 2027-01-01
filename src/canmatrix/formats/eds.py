import logging
# import canmatrix
import typing
import canopen.objectdictionary.eds
import canopen.objectdictionary.datatypes
import codecs
import copy
import re 
import math

from canmatrix.Frame import Frame
from canmatrix.Signal import Signal
from canmatrix.SignalGroup import SignalGroup
from canmatrix._canmatrix import CanMatrix
from canmatrix.ArbitrationId import ArbitrationId

logger = logging.getLogger(__name__)


# name and size in bits, size 0: not a number, ignored in SDOs
datatype_mapping = {0x1: ["BOOLEAN", 1],
                    0x2: ["INTEGER8", 8],
                    0x3: ["INTEGER16", 16],
                    0x4: ["INTEGER32", 32],
                    0x5: ["UNSIGNED8", 8],
                    0x6: ["UNSIGNED16", 16],
                    0x7: ["UNSIGNED32", 32],
                    0x8: ["REAL32", 32],
                    0x9: ["VISIBLE_STRING", 0],
                    0xA: ["OCTET_STRING", 0],
                    0xB: ["UNICODE_STRING", 0],
                    0xC: ["TIME_OF_DAY", 0],
                    0xD: ["TIME_DIFFERENCE", 0],
                    0xF: ["DOMAIN", 0],
                    0x10: ["INTEGER24", 24],
                    0x11: ["REAL64", 64],
                    0x12: ["INTEGER40", 40],
                    0x13: ["INTEGER48", 48],
                    0x14: ["INTEGER56", 56],
                    0x15: ["INTEGER64", 64],
                    0x16: ["UNSIGNED24", 24],
                    0x18: ["UNSIGNED40", 40],
                    0x19: ["UNSIGNED48", 48],
                    0x1A: ["UNSIGNED56", 56],
                    0x1B: ["UNSIGNED64", 64],
                    }

# reserved or invalid data types, handled like the types without a size
unknown_datatype = ["UNKNOWN", 0]

cmd_values = {  1: 'switch to state "Operational"',
                2 : 'switch to state "Stop"',
                0x80 : 	'switch to state "Pre-Operational"',
                0x81 :	'Reset Node',
                0x82: 	'Reset Communication'}


def name_cleanup(in_str):
    rets_str = re.sub("[^A-Za-z0-9]", '_', in_str)
    return rets_str

def get_bit_length(data_type_code):
    return  datatype_mapping.get(data_type_code, unknown_datatype)[1]
def get_data_type_name(data_type_code):
    return  datatype_mapping.get(data_type_code, unknown_datatype)[0]
    
def create_signal(name, data_type_code, **kwargs):  # type: (str, int, **typing.Any) -> Signal
    """Create a signal with the sign and the float type of the CANopen data type."""
    datatype_name = get_data_type_name(data_type_code)
    return Signal(
        name=name,
        is_signed=datatype_name.startswith(("INTEGER", "REAL")),
        is_float=datatype_name.startswith("REAL"),
        **kwargs
    )

def format_index(index, subindex):
    return f"Index: 0x{index:04X}{subindex:02X}"

def add_signal_group(frame, name, group_id, members):  # type: (Frame, str, int, typing.List[Signal]) -> None
    """Group the given signals. The names of sub-objects repeat between objects, so they do not identify a signal."""
    group = SignalGroup(name, group_id)
    for signal in members:
        group.add_signal(signal)
    frame.signalGroups.append(group)

def load(f, **options):  # type: (typing.IO, **typing.Any) -> CanMatrix
    eds_import_encoding = options.get("edsImportEncoding", 'iso-8859-1')
    node_id = options.get("eds_node_id", 0)
    generic = options.get("generic", False)
    fp = codecs.getreader(eds_import_encoding)(f)
    od = canopen.objectdictionary.eds.import_eds(fp, node_id)
    db = CanMatrix()
    signal_group_counter = 1

    node_name = od.device_information.product_name
    if not node_name:
        node_name = "DUMMY"
    plc_name = "PLC"
    if generic is True:
        nm_out = Frame(name="NMT_Out_Request", size=2, arbitration_id=ArbitrationId(id=0), transmitters=[plc_name])
        sig_cmd = Signal(name="nmt_CMD", size=8, start_bit = 0, receivers=[node_name])
        for val, val_name in cmd_values.items():
            sig_cmd.add_values(val, val_name)
        nm_out.add_signal(sig_cmd)
        nm_out.add_signal(Signal(name="Node_ID", size=8, start_bit = 8, receivers=[node_name]))
        db.add_frame(nm_out)

        nm_responde = Frame(name="NMT_Response_Frame_In", size=8, arbitration_id=ArbitrationId(id=0x700+node_id), transmitters=[node_name])
        response_sig1 = Signal(name="NMT_Response_1", size=32, start_bit = 0, receivers=[plc_name])
        nm_responde.add_signal(response_sig1)
        response_sig2 = Signal(name="NMT_Response_2", size=32, start_bit = 32, receivers=[plc_name])
        nm_responde.add_signal(response_sig2)
        db.add_frame(nm_responde)

        sync = Frame(name="SYNC", size=0, arbitration_id=ArbitrationId(id=0x80), transmitters=[plc_name])
        db.add_frame(sync)

        emcy = Frame(name="EMCY", size=8, arbitration_id=ArbitrationId(id=0x80+node_id), transmitters=[node_name])
        emcy.add_signal(Signal(name="EMCY_Error_Code", size=16, start_bit=0, receivers=[plc_name]))
        emcy.add_signal(Signal(name="E_Reg", size=8, start_bit=16, receivers=[plc_name]))
        emcy.add_signal(Signal(name="E_Number", size=8, start_bit=24, receivers=[plc_name]))
        db.add_frame(emcy)

    # The names are from the point of view of the node: it receives requests from the PLC and transmits the responses.
    sdo_down = Frame(name="SDO_receive", size=8, arbitration_id=ArbitrationId(id=0x600+node_id), transmitters=[plc_name])
    sig_cmd = Signal(name="CCS", size=3, start_bit=5, receivers=[node_name], is_signed=False)
    sig_cmd.is_multiplexer = True
    sdo_down.is_complex_multiplexed = True
    sig_cmd.multiplex = "Multiplexor"
    sdo_down.add_signal(sig_cmd)
    index = Signal(name="IDX", size=24, start_bit=8, receivers=[node_name], is_signed=False)
    index.multiplex = "Multiplexor"
    index.is_multiplexer = True
    index.mux_val = 1
    # 1 writes an object (download request), 2 reads it (upload request)
    index.mux_val_grp.append([ 1, 2])
    index.muxer_for_signal = "CCS"
    sdo_down.add_signal(index)
    db.add_frame(sdo_down)

    sdo_up = Frame(name="SDO_transmit", size=8, arbitration_id=ArbitrationId(id=0x580+node_id), transmitters=[node_name])
    sig_cmd = Signal(name="SCS", size=3, start_bit=5, receivers=[plc_name], is_signed=False)
    sig_cmd.is_multiplexer = True
    sdo_up.is_complex_multiplexed = True
    sig_cmd.multiplex = "Multiplexor"
    sdo_up.add_signal(sig_cmd)

    index = Signal(name="IDX", size=24, start_bit=8, receivers=[plc_name], is_signed=False)
    index.multiplex = "Multiplexor"
    index.is_multiplexer = True
    index.mux_val = 2
    index.mux_val_grp.append([ 2, 2])
    index.muxer_for_signal = "SCS"
    sdo_up.add_signal(index)
    db.add_frame(sdo_up)


    for obj in od.values():
        if isinstance(obj, canopen.objectdictionary.ODVariable):
            subindex = 0
            combined_value = int(f"{subindex:02X}{obj.index:04X}", 16)
            signal_name = name_cleanup(obj.name)
            size = get_bit_length(obj.data_type)
            if size == 0:
                logger.info("Ignoring " + signal_name + " size 0")
                continue
            # obj.data_type is None only for unknown types, which get_bit_length maps
            # to bit length 0 and which are skipped above (size == 0) -- int here
            new_sig = create_signal(signal_name, typing.cast(int, obj.data_type), size=size, start_bit=32, receivers=[node_name])

            new_sig.mux_val = combined_value
            new_sig.mux_val_grp.append([ combined_value, combined_value])
            new_sig.muxer_for_signal = "IDX"
            sdo_down.add_signal(new_sig)
            up_sig = copy.deepcopy(new_sig)
            up_sig.muxer_for_signal = "IDX"

            up_sig.receivers = [plc_name]
            sdo_up.add_signal(up_sig)
        elif isinstance(obj, canopen.objectdictionary.ODRecord):
            members = []  # type: typing.List[Signal]
            for subobj in obj.values():
                combined_value = int(f"{subobj.subindex:02X}{obj.index:04X}", 16)
                signal_name = name_cleanup(subobj.name)
                size = get_bit_length(subobj.data_type)
                if size == 0:
                    logger.info("Ignoring " + signal_name + " size 0")
                    continue

                new_sig = create_signal(signal_name, subobj.data_type, size=size, start_bit=32, receivers=[node_name])
                new_sig.mux_val = combined_value
                new_sig.mux_val_grp.append([ combined_value, combined_value])
                new_sig.muxer_for_signal = "IDX"
                sdo_down.add_signal(new_sig)
                members.append(new_sig)
                up_sig = copy.deepcopy(new_sig)
                up_sig.muxer_for_signal = "IDX"

                up_sig.receivers = [plc_name]
                sdo_up.add_signal(up_sig)
            if len(members) > 0:
                add_signal_group(sdo_down, "SG_R_" + name_cleanup(obj.name), signal_group_counter, members)
                signal_group_counter += 1

        elif isinstance(obj, canopen.objectdictionary.ODArray):
            members = []
            for subobj in obj.values():
                combined_value = int(f"{subobj.subindex:02X}{obj.index:04X}", 16)
                signal_name = name_cleanup(subobj.name)
                size = get_bit_length(subobj.data_type)
                if size == 0:
                    logger.info("Ignoring " + signal_name + " size 0")
                    continue

                new_sig = create_signal(signal_name, subobj.data_type, size=size, start_bit=32, receivers=[node_name])
                new_sig.mux_val = combined_value
                new_sig.mux_val_grp.append([ combined_value, combined_value])
                new_sig.muxer_for_signal = "IDX"
                sdo_down.add_signal(new_sig)
                members.append(new_sig)
                up_sig = copy.deepcopy(new_sig)
                up_sig.muxer_for_signal = "IDX"
                up_sig.receivers = [plc_name]
                sdo_up.add_signal(up_sig)
            if len(members) > 0:
                add_signal_group(sdo_down, "SG_A_" + name_cleanup(obj.name), signal_group_counter, members)
                signal_group_counter += 1


    for start_index, rx_tx_config in {0x1400 : {"transmitter": [], "receiver": [node_name]}, 0x1800: {"transmitter": [node_name], "receiver": []}}.items():       
        for comm_index in range(start_index, start_index + 0x200):
            map_index = comm_index + 0x200
            if comm_index not in od or map_index not in od:
                continue

            # Retrieve the COB-ID
            comm_param = od[comm_index] #od.get(comm_index)
            cob_id_entry = comm_param.get(1) if comm_param else None
            if not cob_id_entry or cob_id_entry.default is None:
            # print(f"  Warning: No valid COB-ID found for {pdo_type} PDO at index 0x{comm_index:04X}. Skipping.")
                continue
            # bit 29 marks a 29 bit identifier
            extended = bool(cob_id_entry.default & 0x20000000)
            cob_id = cob_id_entry.default & (0x1FFFFFFF if extended else 0x7FF)
            pdo_name = name_cleanup(od[comm_index].name)
            frame = Frame(name=pdo_name, transmitters=rx_tx_config["transmitter"])
            frame_id = cob_id
            frame.arbitration_id = ArbitrationId(id=frame_id, extended=extended)
            db.add_frame(frame)
            mapping_param = od.get(map_index)
            if not mapping_param:
    #            print(f"  Warning: No mapping parameter found for {pdo_type} PDO at index 0x{map_index:04X}.")
                continue
            num_entries = mapping_param[0].default if 0 in mapping_param else 0
            if num_entries is None:
                # the default value is optional, use all entries of the mapping
                num_entries = max(mapping_param)
            current_bit_start = 0
            for subindex in range(1, num_entries + 1):
                mapping_entry = mapping_param.get(subindex)
                if not mapping_entry or mapping_entry.default is None:
                    #print(f"  Warning: Subindex {subindex} missing for mapping parameter at 0x{map_index:04X}.")
                    continue

                # Decode the mapping entry
                mapping_value = mapping_entry.default
                obj_index = (mapping_value >> 16) & 0xFFFF
                obj_subindex = (mapping_value >> 8) & 0xFF
                bit_length = mapping_value & 0xFF
                start_bit = current_bit_start
                current_bit_start += bit_length
                frame.size = math.ceil(current_bit_start / 8)

                # Fetch the mapped object
                mapped_obj = od.get_variable(obj_index, obj_subindex)
                if not mapped_obj:
                    #print(f"  Warning: Could not find object at Index: 0x{obj_index:04X}, Subindex: {obj_subindex}.")
                    continue
                signal_name = name_cleanup(mapped_obj.name)
                new_sig = create_signal(signal_name, mapped_obj.data_type, size=bit_length, start_bit=start_bit,
                                        factor=mapped_obj.factor)
                # LowLimit and HighLimit are raw values
                if mapped_obj.min is not None:
                    new_sig.min = new_sig.raw2phys(mapped_obj.min)
                if mapped_obj.max is not None:
                    new_sig.max = new_sig.raw2phys(mapped_obj.max)
                new_sig.receivers = rx_tx_config["receiver"]
                frame.add_signal(new_sig)

    db.update_ecu_list()   
    for ecu in db.ecus:
        db.rename_ecu(ecu.name, name_cleanup(ecu.name))
    return db
