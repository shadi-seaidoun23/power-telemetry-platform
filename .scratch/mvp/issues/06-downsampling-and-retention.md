# 06: Downsampling and retention

**What to build:** Long time ranges stay fast and storage stays bounded. Samples roll up into 1-minute and 1-hour continuous aggregates; raw Samples are compressed after 1 day; retention keeps raw 7 days, 1-minute 90 days and 1-hour 1 year. The read API's `resolution` parameter (`raw|1m|1h`) serves the matching table.

**Blocked by:** 02

**Status:** ready-for-human

- [ ] Continuous aggregates hold avg, min, max and count per (Node, metric, bucket)
- [ ] Compression policy on raw Samples after 1 day, segmented by Node and metric
- [ ] Retention policies match the spec and are set from config
- [ ] `GET /v1/nodes/{id}/metrics` honours `resolution`; an invalid value gets 422
- [ ] Integration test: ingest Samples over a span, refresh aggregates, and check the 1-minute and 1-hour values through the API
- [ ] A short note (README or ADR addendum) explains the retention numbers
