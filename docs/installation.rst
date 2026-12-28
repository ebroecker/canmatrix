Installation
============

Canmatrix requires Python 3.8 or newer. Install the latest release with::

    python -m pip install canmatrix

To install a source checkout instead, run this command in the repository root::

    python -m pip install .

Both commands install the ``canconvert`` and ``cancompare`` console scripts.
They can also be run without installing the scripts::

    python -m canmatrix.cli.convert --help
    python -m canmatrix.cli.compare --help

Required dependencies
_____________________

The base installation requires ``attrs>=19.2.0`` and ``click``. Format-specific
libraries are optional and are installed through extras.

Optional formats
________________

.. list-table::
   :header-rows: 1

   * - Extra
     - Formats
     - Additional packages
   * - ``arxml``
     - ARXML
     - ``lxml``
   * - ``fibex``
     - Fibex XML
     - ``lxml``
   * - ``kcd``
     - KCD
     - ``lxml``
   * - ``odx``
     - ODX
     - ``lxml``
   * - ``yaml``
     - YAML
     - ``pyyaml``
   * - ``xls``
     - XLS
     - ``xlrd==1.2.0``, ``xlwt``
   * - ``xlsx``
     - XLSX
     - ``openpyxl``
   * - ``ldf``
     - LDF
     - ``ldfparser``
   * - ``eds``
     - CANopen EDS
     - ``canopen``

DBC, DBF, JSON, CSV, SYM, Scapy and Wireshark exports need no additional
package beyond the base installation. Install only the extras you need, for
example::

    python -m pip install "canmatrix[arxml,kcd,xlsx,yaml]"

For a source checkout, include the extras in the local package specification::

    python -m pip install ".[arxml,kcd,xlsx,yaml]"

Building the documentation
__________________________

Install the documentation requirements and build the HTML pages from the
repository root::

    python -m pip install -r requirements_docs.txt
    python -m sphinx -b html docs docs/build/html
