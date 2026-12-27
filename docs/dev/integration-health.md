# Integration health

Home Assistant 2026.12 gives each integration a Health dialog (Settings →
Devices & Services → ⋮ → Health). It is frontend only: it combines data core
has offered for years (the entry's state, its entities, repairs, reauth and
reconfigure flows, `system_log`, `integration/setup_info`), so the Health view
reads the same sources directly and works on every core we support.

## What we take from it

- **Entry states.** `setup_error`, `setup_retry`, `migration_error` and
  `failed_unload` are integration errors, the same set as
  `integration_manager._PROBLEM_STATES`, so the Health view and the chat agree
  on what is "not working". A failed unload is fixed by a restart and a failed
  migration by updating or re-adding, never in the integration's settings, so
  the signal carries `restart_required` / `migration_failed`, set from ANY
  failing entry of the domain (the signal keeps only the first entry's text).
- **Setup time** (`slow_setups`). `async_get_setup_timings` is measured once
  while Home Assistant boots and kept until the next restart; reloads are not
  timed. Since core 2026.12.0 it leaves out time spent waiting on other
  integrations; before, it included it, which the generous threshold absorbs.
- **Errors in the log** (`log_errors`). `system_log` records, errors and
  criticals only, attributed with `system_log_export.attribute_domain` and
  the manifests' `loggers`, as the export does.

## Rules

- **Only integrations the owner added** (a config entry, not Selora, not
  disabled). The cards send the owner to that integration; core or YAML
  integrations (`recorder` after a migration, `automation`, `template`) have
  nothing there to change.
- **A failing integration has one card**: its integration error. Its slow
  start and its errors are that failure, so neither check reports a domain in
  `failing_integration_domains`.
- **Neither check is pushed** (not in `NOTIFY_CHECKS`). Both read history
  since the last restart with no way to tell a fault that stopped from one
  still breaking something, and HA's own dialog calls any single error red.
  A log card needs repeats (`_LOG_ERRORS_MIN`) and an error inside
  `_LOG_ERRORS_WINDOW`.
- **A log line on a card is redacted** (`system_log_export.redact`): the
  technical details go to the model with Ask.
- **Without `system_log` the log check is clear, not errored.** An errored
  check logs an exception each audit, which would make Selora the integration
  filling the log.
- Reconfigure flows and integrations' `system_health` info are not used: a
  reconfigure is started by the owner, and `system_health` info is free-form
  with no status to judge.
