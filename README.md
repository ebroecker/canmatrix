## Canmatrix is a python package to read and write several CAN (Controller Area Network) database formats.

[![PyPI](https://img.shields.io/pypi/v/canmatrix.svg)](https://pypi.org/project/canmatrix/)
[![PyPI - Python Version](https://img.shields.io/pypi/pyversions/canmatrix.svg)](https://pypi.org/project/canmatrix/)
[![Coverall](https://coveralls.io/repos/github/ebroecker/canmatrix/badge.svg?branch=development)](https://coveralls.io/github/ebroecker/canmatrix?branch=development)
[![GitHub issues](https://img.shields.io/github/issues-raw/ebroecker/canmatrix.svg)](https://github.com/ebroecker/canmatrix/issues)


## About

***Canmatrix*** implements a "Python Can Matrix Object" which describes the can-communication and the needed objects (Boardunits, Frames, Signals, Values, ...)
***Canmatrix*** also includes two **Tools** (canconvert and cancompare) for converting and comparing **CAN** databases.

- Multiple formats automotive related communication matrix file parsing.
- CAN message encoding and decoding.

**Supported file formats for import:**

    .arxml autosar system description
    .dbc candb / Vector
    .dbf Busmaster (open source!)
    .eds CANopen
    .json structured export/import
    .kcd kayak (open source!)
    .ldf LIN bus
    .odx diagnostic file
    .sym peak pcan can description
    .xls/.xlsx Excel workbooks
    .xml Fibex
    .yaml structured export/import (same structure as json)

**Supported file formats for export:**

    .arxml
    .csv
    .dbc
    .dbf
    .json (including optional Canard-compatible output)
    .kcd
    .lua (Wireshark dissector)
    .py (Scapy decoder)
    .sym
    .xls/.xlsx
    .xml (Fibex)
    .yaml structured export/import (same structure as json)

Optional format dependencies can be installed with extras such as
`canmatrix[arxml,kcd,xlsx,yaml]`; see the installation documentation for all extras.

Project Homepage: https://github.com/ebroecker/canmatrix

Documentation: https://canmatrix.readthedocs.io


## What people use canmatrix for

Canmatrix is used as a building block in many different workflows, for example:

- Converting AUTOSAR arxml system descriptions into dbc, including multiple networks from one file
- Bridging requirements tools via DOORS ↔ Excel ↔ DBC roundtrips
- Manipulating PEAK .sym files from Python (duplicating frames, incrementing IDs) instead of using the Symbol Editor
- Using the json export as an interchange format for tools written in other languages
- Embedding canmatrix as the in-memory communication model inside larger tools — parsing, format conversion, runtime signal encode/decode for simulation and replay
- Extracting basic ethernet cluster information from arxml (`--arxmlEthernet`, experimental)

Curious what others build with canmatrix, or want to share your own use case?
Join the discussion: https://github.com/ebroecker/canmatrix/discussions/1135


## Installation

https://canmatrix.readthedocs.io/en/latest/installation.html

[Chinese Translation / 安装中文方法解释及注意事项](https://github.com/ebroecker/canmatrix/wiki/%E5%AE%89%E8%A3%85%E4%B8%AD%E6%96%87%E6%96%B9%E6%B3%95%E8%A7%A3%E9%87%8A%E5%8F%8A%E6%B3%A8%E6%84%8F%E4%BA%8B%E9%A1%B9)


## Contributing

Source Code, Documentation, Examples, Report issues and Any other contributions are **extremely appreciated**.

1. Fork the Project
2. Create your Feature Branch (`git checkout -b feature/AmazingFeature`)
3. Commit your Changes (`git commit -m 'Add some AmazingFeature'`)
4. Push to the Branch (`git push origin feature/AmazingFeature`)
5. Open a Pull Request