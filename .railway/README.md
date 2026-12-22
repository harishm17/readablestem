# Railway configuration

This project defines its Railway infrastructure in code.

For this repository: `railway.ts` is the whole production project (services `web`, `cron` and
`backup`, Postgres, both volumes), imported from the live project on 2026-10-21. There is no
`railway.json` or `railway.toml`, and `tests/test_railway_config.py` fails if one appears. Variables
are listed by name only (`preserve()`); values stay in Railway. The rules for changing it, and how
code is deployed (`railway up --service web|cron`, which this file never does), are in
[`docs/deploy-railway.md`](../docs/deploy-railway.md).
