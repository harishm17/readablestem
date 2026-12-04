"""ReadableSTEM: assists with making STEM course materials accessible.

`__version__` is the package's own. The version that results and eval reports are measured
under is `readablestem.pipeline.run.PIPELINE_VERSION`, bumped when the conversion's behaviour
changes (docs/eval.md, "Versions of the committed reports").
"""

__version__ = "0.1.0"

import os as _os

# ONNX Runtime (the layout and table models PyMuPDF loads) sends usage telemetry to Microsoft
# unless this is set: onnxruntime 1.31 opens a TLS connection from every process that creates a
# session, about 15 s after the first one. No process of this package may talk to a service the
# deployment does not name, so it is turned off here, before anything imports onnxruntime, and
# in the environment every PDF child gets (core/childenv.py).
_os.environ["ORT_DISABLE_TELEMETRY"] = "1"
