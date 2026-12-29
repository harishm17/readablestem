"""ReadableSTEM: assists with making STEM course materials accessible.

A release is named by its pipeline version, `readablestem.pipeline.version.PIPELINE_VERSION`, bumped
when the conversion's behaviour changes (docs/eval.md, "Versions of the committed reports"); the
HTML it writes carries `pipeline.assemble.RENDER_VERSION`. The package version in pyproject.toml
is never bumped, so nothing a person reads names it: the review record, the file's generator tag
and `readablestem --version` name the pipeline version.
"""

import os as _os

# ONNX Runtime (the layout and table models PyMuPDF loads) sends usage telemetry to Microsoft
# unless this is set: onnxruntime 1.31 opens a TLS connection from every process that creates a
# session, about 15 s after the first one. No process of this package may talk to a service the
# deployment does not name, so it is turned off here, before anything imports onnxruntime, and
# in the environment every PDF child gets (core/childenv.py).
_os.environ["ORT_DISABLE_TELEMETRY"] = "1"
