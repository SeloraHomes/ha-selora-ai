# Health issue events

`health_events.py` announces the Health view's device problems on the bus, so
a homeowner can get a push when one arises and lose it when it clears, without
opening the panel. Its reader is a notification automation, and a push that
fires and clears within minutes teaches the owner to mute it.

## Surface

- `selora_ai_health_issue_raised` / `selora_ai_health_issue_cleared`, payload
  `HealthIssue` (`types.py`): `issue_id`, `check`, `severity`, `title`,
  `detail`, `device_id`, `entities`, `link`, `since`, `active_issues`.
- `sensor.…_health_issues`: the count of confirmed issues, a count per check,
  and the first 25 issues in an unrecorded `issues` attribute.
- `binary_sensor.…_health_problem` (`problem`): on while any is confirmed
  **and** the score is below the green bands (`HEALTH_GOOD_BANDS`, 80 and up).
  Most homes always have something offline, so "any issue" stays on for good
  and contradicts a green gauge. The confirmed issue is required too: advice
  (automation hygiene, updates) also costs points and is not a device problem.

Both entities are unavailable while Insights is off or before its first audit,
never "no problem"; the binary sensor also when the last audit has no score.

## Rules

- **Never one entity per issue.** Issues come and go every scan; entities
  that did would churn the registry and the recorder and leave orphans. The
  per-issue surface is the events, and the entities are fixed aggregates.
- **The source is the audit's findings**, the device-collapsed cards the Health
  view shows (`NOTIFY_CHECKS`), not the raw per-entity signals, so a push
  reads like the card, and a dead device with five entities is one push.
  An expiring sign-in is announced too (`credential-expiry.md`): its push
  comes days before the integration fails.
  Automation hygiene and pending updates are advice and are not announced,
  and neither are HA repairs: HA lists them itself, most are deprecations or
  data fixes, and an error repair that breaks an integration already reaches
  the owner as that integration's card.
- **A device down only because its integration failed is the integration's
  issue.** Every device of a config entry in error or awaiting reauth goes
  unavailable with it; the integration card names them, and none gets an
  offline card that sends the owner to check its power. A rejected login reads
  as one ("needs you to sign in again"), recognised from a reauth flow or, for
  integrations that never start one, from the failure text (`is_auth_failure`).
- **A device its radio network reports dead is offline, whatever its entities
  show.** Z-Wave JS leaves a dead node's entities available, frozen at their
  last readings; only its `node_status` sensor says `dead`. Any "is this device
  down" rule that reads entity states must also read `radio_liveness` (the
  monitor, the panel's collapse, and the export roster's `unavailable_entities`),
  or a dead node reads as healthy. Its card never offers Delete: Z-Wave refuses
  to delete a node still in the controller; past the removal window it points to
  Remove failed node instead.
- **So is a repair about a failing integration.** Every open repair whose
  `issue_domain` has an integration error (HA's own reauth repair included)
  is named on that integration's card and linked from it (`repairs`), and gets
  no Repairs card or score points of its own. The export marks it
  `integration_failing`, so Connect can draw the same link.
- **`issue_id` is `<check>:<device_id | entity | link>`** and stays stable across
  audits; automations use it as the notification `tag`.
- **Evidence is a health scan, not an audit.** The device checks read the
  signals the last scan stored, so an audit with no new `last_scan` behind it
  (the daily periodic run, a re-run) is skipped, per check: one that errored
  on a scan can still take it on a later audit. Windows are measured
  between scan timestamps. Raised needs a later scan to still find the issue
  `HEALTH_EVENT_CONFIRM_SECS` after it first appeared, with no scan in between
  missing it; cleared needs it missing for the same window, and only for an
  issue that was raised. The window is below the default scan interval, so
  the next scan confirms.
- **A check that errored keeps its issues as they were.** Reading its empty
  findings as resolved would send an "all clear" for a failure to look.
- **Boot evidence is skipped**: no processing while `AuditRunner.is_settling()`,
  and no scan taken before the settle deadline (the first scan runs inside
  it). Devices that haven't reconnected yet are not problems.
- **Each check's first successful run is a silent baseline.** Without it, an
  upgrade would push every standing problem at once. Per check, not per
  tracker: a check that errored on the first audit baselines when it first
  succeeds. Baseline issues count in the entities and leave without a clear,
  after the same missing window as an announced one: dropped on one missed
  scan, a standing problem would come back as new and be pushed.
- **The cleared event repeats the raised wording.** An announced issue's
  payload is frozen, so the clear names what the owner was told about.
- **State persists in the health store** (`meta.health_events`), so a restart
  neither repeats a raise nor drops a clear it owes. The disk is written only
  when a record changes; re-processing a scan after a crash reaches the same
  records.

## Automation

An audit that finds several problems fires one event per issue at once, and
each event fires only once. In the default `single` mode every event after the
first is dropped while the first push is being sent, so the automation runs in
`parallel`. A tap opens the page that fixes the problem: `url` on iOS,
`clickAction` on Android.

```yaml
mode: parallel
max: 500
triggers:
  - trigger: event
    event_type: selora_ai_health_issue_raised
    id: raised
  - trigger: event
    event_type: selora_ai_health_issue_cleared
    id: cleared
actions:
  - action: notify.mobile_app_phone
    data:
      title: "{{ trigger.event.data.title }}"
      message: >-
        {{ trigger.event.data.detail if trigger.id == 'raised' else 'clear_notification' }}
      data:
        tag: "{{ trigger.event.data.issue_id }}"
        url: >-
          {{ trigger.event.data.link or (('/config/devices/device/' ~ trigger.event.data.device_id) if trigger.event.data.device_id else '/selora-ai/insights') }}
        clickAction: >-
          {{ trigger.event.data.link or (('/config/devices/device/' ~ trigger.event.data.device_id) if trigger.event.data.device_id else '/selora-ai/insights') }}
```
