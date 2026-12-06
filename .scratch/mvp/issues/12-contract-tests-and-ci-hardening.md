# 12: Contract tests and CI hardening

**What to build:** CI proves the API keeps its promises. Schemathesis tests the running API against its own OpenAPI document; Python services must keep 80% coverage; Docker images for every service build in CI.

**Blocked by:** 03

**Status:** ready-for-agent

- [ ] Schemathesis runs in CI against the API started with a Testcontainers or Compose database
- [ ] Any Schemathesis failure found is fixed or documented as a deliberate exception
- [ ] Coverage gate of 80% on Python services fails CI when missed
- [ ] CI builds Docker images for each service (no push)
- [ ] CI badge and coverage badge ready for the README
