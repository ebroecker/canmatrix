What people use canmatrix for
==============================

Canmatrix is used as a building block in many different workflows, for
example:

* Converting AUTOSAR arxml system descriptions into dbc, including multiple
  networks from one file
* Bridging requirements tools via DOORS <-> Excel <-> DBC roundtrips
* Manipulating PEAK .sym files from Python (duplicating frames, incrementing
  IDs) instead of using the Symbol Editor
* Using the json export as an interchange format for tools written in other
  languages
* Embedding canmatrix as the in-memory communication model inside larger
  tools -- parsing, format conversion, runtime signal encode/decode for
  simulation and replay
* Extracting basic ethernet cluster information from arxml
  (``--arxmlEthernet``, experimental)

Curious what others build with canmatrix, or want to share your own use case?
Join the discussion: https://github.com/ebroecker/canmatrix/discussions/1135
