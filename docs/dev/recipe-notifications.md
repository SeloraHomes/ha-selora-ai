# Recipe notifications

A recipe that pushes to phones asks the installer which ones, and sends to
exactly those; picking none sends through `notify.notify`, as recipes always
did.

- **Send through each phone's own `notify.mobile_app_<device>` action.** The
  wizard lists the phones' notify entities (one per Companion app phone with
  push on, core 2026.5+), but `notify.send_message` takes only `title` and
  `message`: no `data`, so no `tag`, `clear_notification` or tap URL.
- **The action name is read from core, never built.** It is the slug of the
  name the phone registered with, which neither a renamed entity id nor its
  friendly name keeps. `mobile_app_notify_actions` goes from the entity's
  config entry to mobile_app's target table. Reading the table rather than
  slugifying also catches two phones registered under one name: they share one
  action, and only one of them is its target.
- **Every picked phone gets an action, or the install stops.** The template
  looks each bound phone up in the mapping, so a phone with no action (push
  turned off since, a shared name) halts at validate with a punch-list entry
  naming it, instead of rendering an empty `service:`.
- **No phone picked is a valid answer.** The role is `min_count: 0`; the
  mapping is `{}` and the template's `['']` sends one `notify.notify`. Homes on
  core before 2026.5 have no notify entities to pick, so they land here too.
- **Literal binding mode only**, like every `mapping` input: rebind swaps
  entities without re-running resolvers.

```yaml
# manifest.yaml
roles:
  - id: phones
    title: Phones to notify
    kind: notify
    integration: mobile_app
    min_count: 0
    selection: required
inputs:
  - id: phone_notify_actions
    type: mapping
    resolver: mobile_app_notify_actions
    default: {}
```

```jinja
{% for phone in (roles.phones or ['']) %}
      - service: {{ inputs.phone_notify_actions[phone] if phone else 'notify.notify' }}
        continue_on_error: true
        data: ...
{% endfor %}
```

`continue_on_error` keeps one unreachable phone from stopping the pushes to the
rest. `tests/test_recipes_notify_targets.py` installs this contract.
