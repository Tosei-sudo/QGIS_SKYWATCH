"""
QGIS's compiled modules that QGIS itself does not read at its start, read as
the plugin is loaded: before any thread of ours works.

A compiled module (sip) puts its classes into the table PyQGIS looks through
to wrap every object. Read for the first time while other threads use QGIS's
classes (the reads from the server), it brings QGIS down (Segmentation
fault). Found on 2026-12-27: 「3D マップで見る」 pressed while the buildings
were read; 12 of 12 in a test made for it. The Processing plugin reads the
same two at QGIS's start, so only a QGIS without it was at risk.

So: no such module is imported inside a function (test_qgis_compiled_modules.py).
"""
try:
    from qgis import _3d as three_d
except ImportError:  # A build without the 3D library.
    three_d = None
try:  # `import processing` (made when a tool is used) reads it.
    from qgis import analysis
except ImportError:  # pragma: no cover (depends on the build)
    analysis = None

__all__ = ["analysis", "three_d"]
