"""The pipeline version, apart from `pipeline.run` so that naming it loads nothing else."""

# Raise it when what a conversion stores or writes changes, with an entry in CHANGELOG.md; what the
# release before does with the new values goes in docs/deploy-railway.md ("Roll back").
PIPELINE_VERSION = "0.5.45"
