Command Line Interface
======================


1. **canconvert**:

    converts CAN database formats between all supported formats.
    
    Example: "*canconvert* someArSystemdescription.arxml file.dbc"

2. **cancompare**:

    compares 2 CAN databases (of different or same format).

    Example: "*cancompare* file1.dbc file2.dbc"

    To also save the differences as an Excel report, install the optional
    spreadsheet dependencies and use ``--output`` (or ``-o``)::

        pip install "canmatrix[xlsx]"
        cancompare --output changes.xlsx old.dbc new.dbc

    The report lists each detected change with its object, property, change
    type, and old/new values. Matrix 1 is the old version; matrix 2 is the new
    version. Values are stored as literal text to preserve numeric precision
    and strings. Added or removed objects show their names; this is a change
    report rather than a full database export. Equal databases produce a
    header-only report.

    The report uses the existing comparison logic and filters. Use
    ``--comments`` and ``--attributes`` to include those differences, or
    ``--valueTable`` to ignore value tables. Console output is retained.
    ``--output`` requires an ``.xlsx`` filename and cannot be combined with
    the frame-list-only option ``--frames``. Values exceeding Excel's limit
    of 32767 characters per cell are rejected instead of truncated.


General
_______

If you properly install canmatrix using *pip,* the setuptools create
two executables for you: `canconvert` and `cancompare`. You can find these executables
near to your `python(.exe)`

If you aren't able to find the scripts, you can still run it as

::

$ python -m canmatrix.cli.compare [args]
$ python -m canmatrix.cli.convert [args]

To show help message/usage call ::

    $ canconvert --help
    $ cancompare --help


Another arguments are ::

    $ canconvert -v

Output verbosity


::

    $ canconvert -s

don't print status messages to stdout. (only errors)

::

    $ canconvert -f FORCE_OUTPUT

enforce output format, ignoring output file extension (e.g., -f csv)


Conversion of file formats
__________________________

**convert dbc file to xlsx:**

::

    $ canconvert source.dbc target.xlsx

**convert dbc file to dbf:**

::

    $ canconvert source.dbc target.dbf

**convert arxml file to dbc:**

::

    $ canconvert source.arxml target.dbc

Note: in case of ``.arxml`` there can be multiple can databases in.
Thus the target ``target.dbc`` may in this case be called ``BUS-NAME-IN-ARXML_target.dbc``.
There will be one target ``.dbc`` for each database in ``.arxml``.

Note: in case of ``.arxml`` CAN Frames can be in the Container PDU format.
By default, all PDU-contained frames are converted to multiplexed frames.
With ``--ignorePduContainer`` these frames are dropped instead;
``--no-ignorePduContainer`` selects the default conversion behavior.

You can even convert to the same format:

**convert dbc file to dbc:**

::

    $ canconvert source.dbc target.dbc

Multiple charset support:

**convert dbc file to dbc with different charset:**

::

    $ canconvert --dbcImportEncoding=iso-8859-1 --dbcImportCommentEncoding=cp-1252 --dbcExportEncoding=utf-8 --dbcExportCommentEncoding=utf-8 source.dbc target.dbc

This converts ``source.dbc`` where units are coded in ``iso-8859-1`` and comments are coded in ``cp-1252`` in a ``target.dbc`` where everything is coded in ``utf-8``.
Similar charset conversions are possible or even mandatory for following formats: dbc, dbf and sym.


possible Modifications:
_______________________

**delete zero sized signals:**

::

    $ canconvert --deleteZeroSignals source.dbc target.dbc

will delete signals with 0 bit length from matrix

**delete unwanted attributes from signals:**

::

    $ canconvert --deleteSignalAttributes GenMsgCycleTime,MyAttrib source.dbc target.dbc

will delete the attributes ``GenMsgCycleTime`` and ``MyAttrib`` from all signals in ``source.dbc`` and save the result in ``target.dbc``

**delete unwanted attributes from frames:**

::

    $ canconvert --deleteFrameAttributes GenMsgCycleTime,MyAttrib source.dbc target.dbc

will delete the attributes ``GenMsgCycleTime`` and ``MyAttrib`` from all frames in ``source.dbc`` and save the result in ``target.dbc``

**recalculate DLC:**

::

    $ canconvert --recalcDLC=max source.dbc target.dbc

this will recalculate DLC for each frame in ``source.dbc``.
In ``target.dbc``  the same DLC like in ``source.dbc`` will be stored, except the calculated DLC is bigger.
Than the calculated DLC will be stored.

**recalculate DLC:**

::

    $ canconvert --recalcDLC=force source.dbc target.dbc

this will recalculate DLC for each frame in ``source.dbc``.
In ``target.dbc`` the calculated DLC will be stored independently from ``source.dbc``.

**delete unneeded/obsolete defines:**

::

    $ canconvert --deleteObsoleteDefines source.dbc target.dbc

this will remove all defines which no attribute exist for in ``source.dbc`` and store the result in ``target.dbc``.

**delete ECU:**

::

    $ canconvert --deleteEcu=myEcu,myEcu2 source.dbc target.dbc

this will remove ECUs ``myEcu`` and ``myEcu2`` in ``source.dbc`` and store the result in ``target.dbc``.

**rename ECU:**

::

    $ canconvert --renameEcu=myEcu:myNewEcu,myEcu2:myNewEcu2 source.dbc target.dbc

this will load ``source.dbc`` and rename ECU ``myEcu`` in ``myNewEcu``  and ``myEcu2`` in ``myNewEcu2``.
The result is stored in ``target.dbc``.

**delete Frame:**

::

    $ canconvert --deleteFrame=myFrame,myFrame2 source.dbc target.dbc

this will remove frames ``myFrame`` and ``myFrame2`` in ``source.dbc`` and store the result in ``target.dbc``.

**rename Frame:**

::

    $ canconvert --renameFrame=myFrame:myNewFrame,myFrame2:myNewFrame2 source.dbc target.dbc

this will load ``source.dbc`` and rename frames ``myFrame`` in ``myNewFrame``  and ``myFrame2`` in ``myNewFrame2``.
The result is stored in ``target.dbc``.

**compress Frame:**

::

    $ canconvert --compressFrame=myFrame,myFrame2,someFrames* source.dbc target.dbc

this will load ``source.dbc`` and compress frames ``myFrame`` in ``myFrame2``  and all frames starting with ``someFrames``.
compress means, it tries to fill gaps between signals.
Works only for frames which have only big_endian signals or frames which have only little_endian singals
Frame name could be * which will compress all frames
The result is stored in ``target.dbc``.


**delete Signal:**

::

    $ canconvert --deleteSignal=mySignal,mySignal2 source.dbc target.dbc

this will remove signales ``mySignal`` and ``mySignal2`` in ``source.dbc`` and store the result in ``target.dbc``.

**rename Signal:**

::

    $ canconvert --renameSignal=mySignal:myNewSignal,mySignal2:myNewSignal2 source.dbc target.dbc

this will load ``source.dbc`` and rename signals ``mySignal`` in ``myNewSignal``  and ``mySignal2`` in ``myNewSignal2``.
The result is stored in ``target.dbc``.

::

  $ canconvert --signalNameFromAttrib=CompuMethodName source.ARXML target.dbc

this will load ``source.arxml`` and create ``target.dbc`` while all signals are named from CompuMethodName in ARXML.
Also known values from ARXML are SysSignalName and ISignalName

**canFD:**

::

    $ canconvert --setFrameFd=myFrame,myFrame2 source.dbc target.dbc

this will set frame-type of  ``myFrame`` and ``myFrame2`` in ``source.dbc`` to CANFD and store the result in ``target.dbc``

::

    $ canconvert --unsetFrameFd=myFrame,myFrame2 source.dbc target.dbc

this will set frame-type of  ``myFrame`` and ``myFrame2`` in ``source.dbc`` to normal (not FD) and store the result in ``target.dbc``


Extract and Merge:
__________________

**extract one ecu out of matrix**

::

    $ canconvert --ecus=REAR_ECU source.dbc target.dbc

This generates a ``target.dbc`` with all Informations out of ``source.dbc`` which are needed for ``REAR_ECU``.
All frames which are received or sent by ``REAR_ECU`` are extracted. Also all attributes of the frames and the ECU.
This is some *lite* ECU-Extract.

**extract multiple ecus out of matrix:**

::

    $ canconvert --ecus=FRONT_ECU,REAR_ECU source.dbc target.dbc

**extract matrix with frames which FRONT_ECU receives and with frames REAR_ECUS transmits:**

::

    $ canconvert --ecus=FRONT_ECU:rx,REAR_ECU:tx source.dbc target.dbc




**extract frame[s] out of matrix:**

::

    $ canconvert --frames=REAR_FRAME,FRONT_FRAME source.dbc target.dbc

Extracts the frames ``REAR_FRAME`` and ``FRONT_FRAME`` with the needed ECUs and attributes.

**merge multiple databases:**

::

    $ canconvert --merge=second.dbc source.dbc target.dbc

Merges ``source.dbc`` and ``second.dbc`` in ``target.dbc``.

**merge ECU from other  database:**

::

    $ canconvert --merge=second.dbc:ecu=REAR_ECU source.dbc target.dbc

Merges REAR_ECU out of ``second.dbc`` with ``source.dbc`` and store result in ``target.dbc``.

**merge FRAME from other database:**

::

    $ canconvert --merge=second.dbc:frame=REAR_FRAME source.dbc target.dbc

Merges REAR_FRAME out of ``second.dbc`` with ``source.dbc`` and store result in ``target.dbc``.

**combinations and multiple extraction possible:**

::

    $ canconvert --merge=second.dbc:ecu=REAR_ECU:ecu=FRONT_ECU:frame=FRAME1:frame=FRAME2 source.dbc target.dbc

Merges REAR_ECU and FRONT_ECU and FRAME1 and FRAME2 out of ``second.dbc`` with ``source.dbc`` and store result in ``target.dbc``.


Selected canconvert options
___________________________

This section lists selected options, not a complete reference. Available
formats depend on the installed extras; see :doc:`formats`. The authoritative
and complete option list is printed by ``canconvert --help``.

  --help

			show help message and exit

  -v

  			Output verbosity

  -s

  			don't print status messages to stdout. (only errors)

  -f FORCE_OUTPUT

  			enforce output format, ignoring output file extension (e.g., -f csv)

  --deleteZeroSignals

  			delete zero length signals (signals with 0 bit length) from matrix default False

  --recalcDLC=RECALCDLC

                        recalculate dlc; max: use maximum of stored and calculated dlc; force: force new calculated dlc

  --jsonExportCanard

  			Export Canard compatible json format

  --ecus=ECUS

  			Copy only given ECUs (comma separated list) to target matrix

  --frames=FRAMES

  			Copy only given Framess (comma separated list) to target matrix

  --merge=MERGE

  			merge additional can databases. Syntax: --merge filename[:ecu=SOMEECU][:frame=FRAME1][:frame=FRAME2],filename2

  --deleteEcu=DELETEECU

                        delete Ecu form databases. (comma separated list) Syntax: --deleteEcu=myEcu,mySecondEcu

  --renameEcu=RENAMEECU

                        rename Ecu form databases. (comma separated list) Syntax: --renameEcu=myOldEcu:myNewEcu,mySecondEcu:mySecondNewEcu

  --deleteFrame=DELETEFRAME

                        delete Frame form databases. (comma separated list) Syntax: --deleteFrame=myFrame1,mySecondFrame

  --renameFrame=RENAMEFRAME

                        rename Frame form databases. (comma separated list) Syntax: --renameFrame=myOldFrame:myNewFrame,mySecondFrame:mySecondNewFrame

  --compressFrame=FRAME

                        compress Frame form databases.  Syntax: --compressFrame=frame1,frame2,*

  --deleteSignal=DELETESIGNAL

                        delete Signal form databases. (comma separated list) Syntax: --deleteSignal=mySignal1,mySecondSignal

  --renameSignal=RENAMESIGNAL

                        rename Signal form databases. (comma separated list) Syntax: --renameSignal=myOldSignal:myNewSignal,mySecondSignal:mySecondNewSignal

  --signalNameFromAttrib=ATTRIBUTENAME

                        change signal_name to given signal attribute Syntax: --signalNameFromAttrib=SysSignalName
                        Example --signalNameFromAttrib SysSignalName
                        ARXML known Attributes: SysSignalName, ISignalName, CompuMethodName


* dbc:

  --dbcImportEncoding

                        Import charset of dbc (relevant for units), maybe utf-8 default iso-8859-1

  --dbcImportCommentEncoding

                        Import charset of Comments in dbc default iso-8859-1

  --dbcExportEncoding

                        Export charset of dbc (relevant for units), maybe utf-8 default iso-8859-1

  --dbcExportCommentEncoding

                        Export charset of comments in dbc default iso-8859-1


* dbf:

  --dbfImportEncoding

                        Import charset of dbf, maybe utf-8 default iso-8859-1

  --dbfExportEncoding

                        Export charset of dbf, maybe utf-8 default iso-8859-1
* sym:

  --symImportEncoding

                        Import charset of sym format, maybe utf-8 default iso-8859-1

  --symExportEncoding

                        Export charset of sym format, maybe utf-8 default iso-8859-1

* xls(x):

  --xlsImportByteBase / --xlsExportByteBase

                        First byte number in the ``Signal Byte No.`` column when
                        reading or writing XLS/XLSX files. Each accepts 0 or 1
                        and defaults to 1. Bit numbering is unchanged.

                        To export with zero-based byte numbers::

                            canconvert --xlsExportByteBase 0 input.dbc output.xlsx

                        To import that file, specify its byte numbering::

                            canconvert --xlsImportByteBase 0 input.xlsx output.dbc

                        Import and export settings are independent. For example,
                        to convert an existing one-based workbook to zero-based::

                            canconvert --xlsImportByteBase 1 --xlsExportByteBase 0 input.xlsx output.xlsx

                        Byte numbering is not detected automatically. These
                        options do not affect CSV files.

  --xlsMotorolaBitFormat

                        Excel format for startbit of motorola coded signals. Valid values: msb, lsb, msbreverse; default msbreverse. `More about start bits <https://github.com/ebroecker/canmatrix/wiki/signal-Byteorder>`_.

* csv/xls/xlsx:

  --additionalSignalAttributes
                        append additional signal columns to CSV/XLS(X), for example:
                        is_signed,attributes["GenSigStartValue"]
  --additionalFrameAttributes
                        append additional frame columns to CSV/XLS(X), for example: is_fd

  XLS(X) files get is_signed, offset, is_float, size and is_fd without these options
  if they cannot be read correctly otherwise.



* arxml:

  --arxmlIgnoreClusterInfo
                        ignore CAN cluster information and import all frames into one matrix; default False
  --arxmlExportVersion
                        set the output AUTOSAR version; supported values are 3.2.3 and 4.1.0; default 4.1.0
  --preferred-languages
                        priority for multilingual comments and descriptions; default EN,DE

* json:

  --jsonExportCanard
                        export the Canard-compatible JSON representation
  --jsonExportAll
                        export the complete matrix representation
  --jsonMotorolaBitFormat
                        start bit format for Motorola signals: msb, lsb or msbreverse; default lsb
  --jsonNativeTypes
                        use native JSON numbers instead of strings for decimal values

* yaml:

  --yamlExportAll
                        export the complete matrix representation
  --yamlMotorolaBitFormat
                        start bit format for Motorola signals: msb, lsb or msbreverse; default lsb
  --yamlNativeTypes
                        use native YAML numbers instead of strings for decimal values; default True
  --yamlFrameIdAsHex
                        export frame IDs as hexadecimal strings; default False

* ldf:

  LDF has no format-specific command-line options. The importer is selected
  automatically for files ending in ``.ldf`` or explicitly with
  ``--input_format ldf`` (short form: ``-i ldf``). General input, output and
  manipulation options can be combined with it, for example::

      canconvert --input_format ldf source.ldf target.dbc

  LDF supports import only. It requires the ``ldf`` extra
  (``python -m pip install "canmatrix[ldf]"``).

* eds:

  --edsImportEncoding
                        import charset for EDS; default iso-8859-1
  --edsNode
                        node ID for EDS; default 1

* scapy and lua:

  These exporters use the common input, output and manipulation options. See
  :doc:`formats` for examples.

Complete option reference
_________________________

The complete and current ``canconvert`` option list, including manipulation,
validation, encoding and format-specific options, is available with::

    canconvert --help

Cancompare options
__________________

.. list-table::
   :header-rows: 1

   * - Option
     - Meaning
   * - ``-v``, ``--verbose``
     - Increase output verbosity.
   * - ``-s``, ``--silent``
     - Only print errors.
   * - ``-f``, ``--frames``
     - List frame names which occur in only one matrix. Cannot be combined with ``--output``.
   * - ``-c``, ``--comments``
     - Include comment differences.
   * - ``-a``, ``--attributes``
     - Include attribute differences.
   * - ``-t``, ``--valueTable``
     - Ignore value-table differences.
   * - ``-o``, ``--output FILE``
     - Also write an XLSX report. FILE must end in ``.xlsx`` and requires the ``xlsx`` extra.
   * - ``--help``
     - Show the complete command help.
