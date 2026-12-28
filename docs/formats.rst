Supported file formats
======================

Canmatrix provides importers and exporters for several CAN database formats.
Availability depends on the installed optional dependencies; see
:doc:`installation` for the corresponding extras. The table describes file-level
import and export support. Support for individual properties such as scaling,
attributes or multiplexing varies by format.

.. list-table::
   :header-rows: 1

   * - Format
     - Import
     - Export
     - Extra
     - Notes
   * - ARXML (``.arxml``)
     - yes
     - yes
     - ``arxml`` (``lxml``)
     - AUTOSAR 3.2.3 and 4.1.0 export
   * - CSV (``.csv``)
     - no
     - yes
     - none
     - Tabular export
   * - DBC (``.dbc``)
     - yes
     - yes
     - none
     - Vector CANdb
   * - DBF (``.dbf``)
     - yes
     - yes
     - none
     - Busmaster
   * - EDS (``.eds``)
     - yes
     - no
     - ``eds`` (``canopen``)
     - CANopen
   * - Fibex (``.xml``)
     - yes
     - yes
     - ``fibex`` (``lxml``)
     - Fibex XML
   * - JSON (``.json``)
     - yes
     - yes
     - none
     - Optional Canard-compatible export
   * - KCD (``.kcd``)
     - yes
     - yes
     - ``kcd`` (``lxml``)
     - Kayak
   * - LDF (``.ldf``)
     - yes
     - no
     - ``ldf`` (``ldfparser``)
     - LIN description
   * - ODX (``.odx``)
     - yes
     - no
     - ``odx`` (``lxml``)
     - Diagnostic data
   * - Scapy (``.py``)
     - no
     - yes
     - none
     - Python decoder
   * - SYM (``.sym``)
     - yes
     - yes
     - none
     - PEAK PCAN Symbol Editor
   * - Wireshark (``.lua``)
     - no
     - yes
     - none
     - Lua dissector
   * - XLS (``.xls``)
     - yes
     - yes
     - ``xls`` (``xlrd==1.2.0``, ``xlwt``)
     - Excel workbook
   * - XLSX (``.xlsx``)
     - yes
     - yes
     - ``xlsx`` (``openpyxl``)
     - Excel workbook
   * - YAML (``.yaml``)
     - yes
     - yes
     - ``yaml`` (``pyyaml``)
     - Mirrors the JSON structure

The format is normally detected from the filename extension. Use
``canconvert --input_format FORMAT`` to override input detection and
``canconvert --force_output FORMAT`` to override the output format. The current
list of available formats is also printed by ``canconvert --help``.

Scapy export
____________

Create a Python frame decoder from a CAN definition::

    canconvert source.dbc target.py

The generated module defines one ``SignalPacket`` subclass per frame and
registers the frame classes with ``bind_layers``. If ``target.py`` is on the
Python path, import it before opening the socket:

.. code-block:: python

    import target
    sock = CANSocket("can0")
    pkt = sock.recv()

Wireshark dissector
___________________

Create a Lua dissector from a DBC file::

    canconvert source.dbc target.lua

Load the generated script in Wireshark::

    wireshark -X lua_script:target.lua

In Wireshark, select *Analyze*, then *Decode As* and choose the generated
dissector for the relevant CAN traffic.
