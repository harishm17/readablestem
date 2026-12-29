"""ReadableSTEM: assists with making STEM course materials accessible.

A release is named by its pipeline version, `readablestem.pipeline.version.PIPELINE_VERSION`, bumped
when the conversion's behaviour changes; the HTML it writes carries
`pipeline.assemble.RENDER_VERSION`. The package version in pyproject.toml is never bumped, so
nothing a person reads names it: the review record, the file's generator tag and
`readablestem --version` name the pipeline version.
"""
