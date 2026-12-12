// ---------------------------------------------------------------------------
// Unified flow item description (triggers, conditions, actions)
// ---------------------------------------------------------------------------
// Replaces panel's _describeFlowItem and card's _formatTrigger/_formatAction
// with a single shared implementation.
// ---------------------------------------------------------------------------

import {
  humanizeToken,
  fmtEntity,
  fmtEntities,
  fmtState,
  fmtDuration,
  fmtWeekdays,
  fmtNumericValue,
  fmtTime,
} from "./formatting.js";

// Normalize a value that HA allows as either a single mapping or a list
// (conditions, sequence, triggers, actions, ...) into an array. `x || []`
// only guards null/undefined — a lone object slips through and later `.map`
// / `.length` throws. Falsy -> [], array -> as-is, scalar/object -> [x].
export function asArray(v) {
  return Array.isArray(v) ? v : v == null || v === false ? [] : [v];
}

// Phrase catalog. Each template is a function so we can interpolate vars
// without runtime string-templating. Adding a locale: copy the EN block,
// translate, keep the same keys + arg order. Missing keys fall back to EN
// (acceptable — uncommon shapes stay English instead of breaking).
const PHRASES = {
  en: {
    when_time_is: (t) => `When the time is ${t}`,
    when_time_is_any: (list) => `When the time is ${list}`,
    or: " or ",
    when_it_is: (ev) => `When it is ${ev}`,
    sun_offset: (label, neg, ev) =>
      `${label} ${neg ? "before" : "after"} ${ev}`,
    sunset: "sunset",
    sunrise: "sunrise",
    when_turns_on: (eid, dur) => `When ${eid} turns on${dur}`,
    when_turns_off: (eid, dur) => `When ${eid} turns off${dur}`,
    when_changes_from_to: (eid, from, to, dur) =>
      `When ${eid} changes from ${from} to ${to}${dur}`,
    when_becomes: (eid, st, dur) => `When ${eid} becomes ${st}${dur}`,
    when_changes_from: (eid, st, dur) => `When ${eid} changes from ${st}${dur}`,
    when_changes_from_to_other: (eid, from, st, dur) =>
      `When ${eid} changes from ${from} to anything other than ${st}${dur}`,
    when_changes_from_other_to: (eid, from, st, dur) =>
      `When ${eid} changes from anything other than ${from} to ${st}${dur}`,
    when_changes_from_other_to_other: (eid, from, st, dur) =>
      `When ${eid} changes from anything other than ${from} to anything other than ${st}${dur}`,
    when_changes_to_other: (eid, st, dur) =>
      `When ${eid} changes to anything other than ${st}${dur}`,
    when_changes_from_other: (eid, st, dur) =>
      `When ${eid} changes away from anything other than ${st}${dur}`,
    when_changes_state: (eid, dur) => `When ${eid} changes state${dur}`,
    for_duration: (d) => ` for ${d}`,
    when_between: (eid, a, b) => `When ${eid} is between ${a} and ${b}`,
    when_rises_above: (eid, v) => `When ${eid} rises above ${v}`,
    when_drops_below: (eid, v) => `When ${eid} drops below ${v}`,
    when_value_changes: (eid) => `When ${eid} value changes`,
    when_ha: (ev) => `When Home Assistant ${ev}`,
    ha_starts: "starts",
    ha_shuts_down: "shuts down",
    ha_changes_state: "changes state",
    every_seconds: (n) => `Every ${n} second${Number(n) === 1 ? "" : "s"}`,
    every_minutes: (n) => `Every ${n} minute${Number(n) === 1 ? "" : "s"}`,
    every_hours: (n) => `Every ${n} hour${Number(n) === 1 ? "" : "s"}`,
    on_time_pattern: "On a time pattern",
    when_template_entity: (e) => `When ${e} condition is met`,
    when_template_met: "When a template condition is met",
    when_event: (n) => `When ${n} happens`,
    when_event_generic: "When an event happens",
    when_health_raised: "When a Selora AI health issue is raised",
    when_health_cleared: "When a Selora AI health issue clears",
    when_device_triggered: (t) => `When a device ${t}`,
    when_named_device: (name, ty) => `When ${name} ${ty}`,
    cond_named_device: (name, ty) => `${name} ${ty}`,
    when_device_is: (t) => `When a device is ${t}`,
    triggered: "triggered",
    zone_enters: "enters",
    zone_leaves: "leaves",
    when_mqtt_topic: (t) => `When a device message arrives (${t})`,
    when_mqtt: "When a device message arrives",
    when_vision_update: "When Selora Vision learns more about something it saw",
    cond_vision_described: "The update is a description",
    cond_vision_camera: (c) => `Seen by ${c}`,
    cond_vision_mentions: (l) => `Its description mentions ${l}`,
    cond_vision_pattern: "Its description matches a pattern",
    vision_more: (n) => `${n} more`,
    vision_word_except: (w, x) => `${w} (not ${x})`,
    when_webhook: "When an outside service sends an update",
    when_tag: (id) => `When a tag is scanned${id ? ` (${id})` : ""}`,
    when_geo: "When a location update is received",
    when_calendar: (ev, entity) => `When a calendar ${ev} begins${entity}`,
    calendar_event: "event",
    on_entity: (e) => ` on ${e}`,
    when_trigger_happens: "When this trigger happens",
    cond_is: (eid, st) => `${eid} is ${st}`,
    cond_between: (eid, a, b) => `${eid} between ${a} and ${b}`,
    cond_above: (eid, v) => `${eid} above ${v}`,
    cond_below: (eid, v) => `${eid} below ${v}`,
    cond_at_least: (eid, v) => `${eid} at least ${v}`,
    cond_at_most: (eid, v) => `${eid} at most ${v}`,
    cond_numeric: (eid) => `${eid} numeric check`,
    cond_after_time: (t) => `after ${t}`,
    cond_before_time: (t) => `before ${t}`,
    cond_on_weekday: (d) => `on ${d}`,
    cond_time_window: "Time window",
    cond_template_true: "Template evaluates to true",
    and: " and ",
    cond_is_not: (eid, st) => `${eid} is not ${st}`,
    cond_prev_is: (st) => `Was ${st} before the change`,
    cond_prev_is_not: (st) => `Was not ${st} before the change`,
    cond_new_is: (st) => `Changed to ${st}`,
    cond_new_is_not: (st) => `Changed to anything but ${st}`,
    cond_template_on: (list) => `Custom check on ${list}`,
    cond_after_sun: (s) => `after ${s}`,
    cond_sun_window: (a, b) => `between ${a} and ${b}`,
    cond_before_sun: (s) => `before ${s}`,
    cond_sun_position: "Sun position",
    cond_all: (n) => `All ${n} conditions must be true`,
    cond_any: (n) => `Any of ${n} conditions is true`,
    cond_none: "None of the conditions are true",
    cond_triggered_by: (label) => `Triggered by “${label}”`,
    cond_at_time: (x) => `at ${x}`,
    cond_in_zone: (eid, z) => `${eid} is in ${z || "zone"}`,
    cond_device: "Device condition",
    notify_quoted: (q) => `Notify: "${q}"`,
    notify_target: (tgt, q) => `Notify ${tgt}: "${q}"`,
    notify_via: (tgt) => `Notify via ${tgt}`,
    send_notification: "Send a notification",
    notify_with: (l) => `Notify with ${l}`,
    notify_target_with: (tgt, l) => `Notify ${tgt} with ${l}`,
    notify_dynamic: "Send a notification with a computed message",
    notify_target_dynamic: (tgt) => `Notify ${tgt} with a computed message`,
    ref_event_field: (f) => `the event's ${f}`,
    ref_new_state: "the new state",
    ref_old_state: "the previous state",
    ref_entity_name: "the entity's name",
    ref_state_of: (e) => `the state of ${e}`,
    say_quoted: (q) => `Say: "${q}"`,
    say_quoted_on: (q, tgt) => `Say "${q}" on ${tgt}`,
    say_with: (l) => `Say ${l}`,
    say_with_on: (l, tgt) => `Say ${l} on ${tgt}`,
    tts_on: (tgt) => `Speak on ${tgt}`,
    tts: "Text-to-speech",
    action_turn_on: "Turn on",
    action_turn_off: "Turn off",
    action_toggle: "Toggle",
    action_lock: "Lock",
    action_unlock: "Unlock",
    action_open_cover: "Open",
    action_close_cover: "Close",
    action_set_temperature: "Set temperature for",
    action_set_value: "Set value for",
    action_send_command: "Send command to",
    action_reload: "Reload",
    extra_brightness: (v) => `at ${v}%`,
    extra_temp: (v) => `to ${v}°`,
    action_volume_set: "Set volume of",
    extra_volume: (v) => `to ${v}`,
    extra_color_temp: (v) => `color temp ${v}`,
    wait_str: (d) => `Wait ${d}`,
    wait_parts: (p) => `Wait ${p}`,
    wait_plain: "Wait",
    wait_until: "Wait until condition is met",
    wait_for_trigger: "Wait for a trigger",
    wait_until_event: (what, limit) => `Wait${limit} until ${what}`,
    wait_limit: (d) => ` up to ${d}`,
    when_prefix: "When ",
    activate_scene: (e) => `Activate scene: ${e}`,
    choose_between: (n) => `Choose between ${n} option${n !== 1 ? "s" : ""}`,
    if_then: (n) =>
      `If conditions are met, run ${n} action${n !== 1 ? "s" : ""}`,
    if_then_else: (n, m) =>
      `If conditions are met, run ${n} action${n !== 1 ? "s" : ""}, otherwise ${m}`,
    repeat_count: (n) => `Repeat ${n} time${n !== 1 ? "s" : ""}`,
    repeat_while: "Repeat while condition holds",
    repeat_until: "Repeat until condition is met",
    repeat: "Repeat",
    parallel: (n) => `Run ${n} actions in parallel`,
    sequence: (n) => `Run a sequence of ${n} steps`,
    set_variables: "Set variables",
    set_variables_list: (list) => `Set ${list}`,
    stop_label: (s) => `Stop: ${s}`,
    fire_event: (e) => `Fire event: ${e}`,
    automation_step: "Automation step",
    joiner_dot: " · ",
  },
  fr: {
    when_time_is: (t) => `Quand l'heure est ${t}`,
    when_time_is_any: (list) => `Quand l'heure est ${list}`,
    or: " ou ",
    when_it_is: (ev) => `Quand c'est ${ev}`,
    sun_offset: (label, neg, ev) => `${label} ${neg ? "avant" : "après"} ${ev}`,
    sunset: "le coucher du soleil",
    sunrise: "le lever du soleil",
    when_turns_on: (eid, dur) => `Quand ${eid} s'allume${dur}`,
    when_turns_off: (eid, dur) => `Quand ${eid} s'éteint${dur}`,
    when_changes_from_to: (eid, from, to, dur) =>
      `Quand ${eid} passe de ${from} à ${to}${dur}`,
    when_becomes: (eid, st, dur) => `Quand ${eid} devient ${st}${dur}`,
    when_changes_from: (eid, st, dur) => `Quand ${eid} quitte ${st}${dur}`,
    when_changes_from_to_other: (eid, from, st, dur) =>
      `Quand ${eid} passe de ${from} à autre chose que ${st}${dur}`,
    when_changes_from_other_to: (eid, from, st, dur) =>
      `Quand ${eid} passe d'autre chose que ${from} à ${st}${dur}`,
    when_changes_from_other_to_other: (eid, from, st, dur) =>
      `Quand ${eid} passe d'autre chose que ${from} à autre chose que ${st}${dur}`,
    when_changes_to_other: (eid, st, dur) =>
      `Quand ${eid} passe à autre chose que ${st}${dur}`,
    when_changes_from_other: (eid, st, dur) =>
      `Quand ${eid} quitte autre chose que ${st}${dur}`,
    when_changes_state: (eid, dur) => `Quand ${eid} change d'état${dur}`,
    for_duration: (d) => ` pendant ${d}`,
    when_between: (eid, a, b) => `Quand ${eid} est entre ${a} et ${b}`,
    when_rises_above: (eid, v) => `Quand ${eid} dépasse ${v}`,
    when_drops_below: (eid, v) => `Quand ${eid} descend sous ${v}`,
    when_value_changes: (eid) => `Quand la valeur de ${eid} change`,
    when_ha: (ev) => `Quand Home Assistant ${ev}`,
    ha_starts: "démarre",
    ha_shuts_down: "s'arrête",
    ha_changes_state: "change d'état",
    every_seconds: (n) =>
      `Toutes les ${n} seconde${Number(n) === 1 ? "" : "s"}`,
    every_minutes: (n) => `Toutes les ${n} minute${Number(n) === 1 ? "" : "s"}`,
    every_hours: (n) => `Toutes les ${n} heure${Number(n) === 1 ? "" : "s"}`,
    on_time_pattern: "Selon un schéma temporel",
    when_template_entity: (e) => `Quand la condition sur ${e} est vraie`,
    when_template_met: "Quand une condition modèle est vraie",
    when_event: (n) => `Quand ${n} se produit`,
    when_event_generic: "Quand un événement se produit",
    when_health_raised: "Quand un problème de santé Selora AI apparaît",
    when_health_cleared: "Quand un problème de santé Selora AI est résolu",
    when_device_triggered: (t) => `Quand un appareil ${t}`,
    when_named_device: (name, ty) => `Quand ${name} ${ty}`,
    cond_named_device: (name, ty) => `${name} ${ty}`,
    when_device_is: (t) => `Quand un appareil est ${t}`,
    triggered: "déclenché",
    zone_enters: "entre dans",
    zone_leaves: "quitte",
    when_mqtt_topic: (t) => `Quand un message d'appareil arrive (${t})`,
    when_mqtt: "Quand un message d'appareil arrive",
    when_vision_update:
      "Quand Selora Vision en apprend plus sur ce qu'elle a vu",
    cond_vision_described: "La mise à jour est une description",
    cond_vision_camera: (c) => `Vu par ${c}`,
    cond_vision_mentions: (l) => `Sa description mentionne ${l}`,
    cond_vision_pattern: "Sa description correspond à un motif",
    vision_more: (n) => `${n} autres`,
    vision_word_except: (w, x) => `${w} (pas ${x})`,
    when_webhook: "Quand un service externe envoie une mise à jour",
    when_tag: (id) => `Quand un tag est scanné${id ? ` (${id})` : ""}`,
    when_geo: "Quand une mise à jour de position est reçue",
    when_calendar: (ev, entity) =>
      `Quand un ${ev} de calendrier commence${entity}`,
    calendar_event: "événement",
    on_entity: (e) => ` sur ${e}`,
    when_trigger_happens: "Quand ce déclencheur se produit",
    cond_is: (eid, st) => `${eid} est ${st}`,
    cond_between: (eid, a, b) => `${eid} entre ${a} et ${b}`,
    cond_above: (eid, v) => `${eid} au-dessus de ${v}`,
    cond_below: (eid, v) => `${eid} en dessous de ${v}`,
    cond_at_least: (eid, v) => `${eid} d'au moins ${v}`,
    cond_at_most: (eid, v) => `${eid} d'au plus ${v}`,
    cond_numeric: (eid) => `vérification numérique de ${eid}`,
    cond_after_time: (t) => `après ${t}`,
    cond_before_time: (t) => `avant ${t}`,
    cond_on_weekday: (d) => `le ${d}`,
    cond_time_window: "Fenêtre temporelle",
    cond_template_true: "Le modèle est évalué à vrai",
    and: " et ",
    cond_is_not: (eid, st) => `${eid} n'est pas ${st}`,
    cond_prev_is: (st) => `Était ${st} avant le changement`,
    cond_prev_is_not: (st) => `N'était pas ${st} avant le changement`,
    cond_new_is: (st) => `Est passé à ${st}`,
    cond_new_is_not: (st) => `Est passé à autre chose que ${st}`,
    cond_template_on: (list) => `Vérification personnalisée sur ${list}`,
    cond_after_sun: (s) => `après ${s}`,
    cond_sun_window: (a, b) => `entre ${a} et ${b}`,
    cond_before_sun: (s) => `avant ${s}`,
    cond_sun_position: "Position du soleil",
    cond_all: (n) => `Les ${n} conditions doivent être vraies`,
    cond_any: (n) => `L'une des ${n} conditions est vraie`,
    cond_none: "Aucune des conditions n'est vraie",
    cond_triggered_by: (label) => `Déclenché par « ${label} »`,
    cond_at_time: (x) => `à ${x}`,
    cond_in_zone: (eid, z) => `${eid} est dans ${z || "la zone"}`,
    cond_device: "Condition d'appareil",
    notify_quoted: (q) => `Notification : « ${q} »`,
    notify_target: (tgt, q) => `Notifier ${tgt} : « ${q} »`,
    notify_via: (tgt) => `Notifier via ${tgt}`,
    send_notification: "Envoyer une notification",
    notify_with: (l) => `Notifier avec ${l}`,
    notify_target_with: (tgt, l) => `Notifier ${tgt} avec ${l}`,
    notify_dynamic: "Envoyer une notification au message calculé",
    notify_target_dynamic: (tgt) => `Notifier ${tgt} avec un message calculé`,
    ref_event_field: (f) => `le champ « ${f} » de l'événement`,
    ref_new_state: "le nouvel état",
    ref_old_state: "l'état précédent",
    ref_entity_name: "le nom de l'entité",
    ref_state_of: (e) => `l'état de ${e}`,
    say_quoted: (q) => `Dire : « ${q} »`,
    say_quoted_on: (q, tgt) => `Dire « ${q} » sur ${tgt}`,
    say_with: (l) => `Dire ${l}`,
    say_with_on: (l, tgt) => `Dire ${l} sur ${tgt}`,
    tts_on: (tgt) => `Parler sur ${tgt}`,
    tts: "Synthèse vocale",
    action_turn_on: "Allumer",
    action_turn_off: "Éteindre",
    action_toggle: "Basculer",
    action_lock: "Verrouiller",
    action_unlock: "Déverrouiller",
    action_open_cover: "Ouvrir",
    action_close_cover: "Fermer",
    action_set_temperature: "Régler la température de",
    action_set_value: "Définir la valeur de",
    action_send_command: "Envoyer la commande à",
    action_reload: "Recharger",
    extra_brightness: (v) => `à ${v}%`,
    extra_temp: (v) => `à ${v}°`,
    action_volume_set: "Régler le volume de",
    extra_volume: (v) => `à ${v}`,
    extra_color_temp: (v) => `temp. de couleur ${v}`,
    wait_str: (d) => `Attendre ${d}`,
    wait_parts: (p) => `Attendre ${p}`,
    wait_plain: "Attendre",
    wait_until: "Attendre que la condition soit vraie",
    wait_for_trigger: "Attendre un déclencheur",
    wait_until_event: (what, limit) => `Attendre${limit} que ${what}`,
    wait_limit: (d) => ` jusqu'à ${d}`,
    when_prefix: "Quand ",
    activate_scene: (e) => `Activer la scène : ${e}`,
    choose_between: (n) => `Choisir parmi ${n} option${n !== 1 ? "s" : ""}`,
    if_then: (n) =>
      `Si les conditions sont remplies, exécuter ${n} action${n !== 1 ? "s" : ""}`,
    if_then_else: (n, m) =>
      `Si les conditions sont remplies, exécuter ${n} action${n !== 1 ? "s" : ""}, sinon ${m}`,
    repeat_count: (n) => `Répéter ${n} fois`,
    repeat_while: "Répéter tant que la condition est vraie",
    repeat_until: "Répéter jusqu'à ce que la condition soit vraie",
    repeat: "Répéter",
    parallel: (n) => `Exécuter ${n} actions en parallèle`,
    sequence: (n) => `Exécuter une séquence de ${n} étapes`,
    set_variables: "Définir des variables",
    set_variables_list: (list) => `Définir ${list}`,
    stop_label: (s) => `Arrêter : ${s}`,
    fire_event: (e) => `Déclencher l'événement : ${e}`,
    automation_step: "Étape d'automatisation",
    joiner_dot: " · ",
  },
  de: {
    when_time_is: (t) => `Wenn die Uhrzeit ${t} ist`,
    when_time_is_any: (list) => `Wenn die Uhrzeit ${list} ist`,
    or: " oder ",
    when_it_is: (ev) => `Wenn ${ev} ist`,
    sun_offset: (label, neg, ev) => `${label} ${neg ? "vor" : "nach"} ${ev}`,
    sunset: "Sonnenuntergang",
    sunrise: "Sonnenaufgang",
    when_turns_on: (eid, dur) => `Wenn ${eid} eingeschaltet wird${dur}`,
    when_turns_off: (eid, dur) => `Wenn ${eid} ausgeschaltet wird${dur}`,
    when_changes_from_to: (eid, from, to, dur) =>
      `Wenn ${eid} von ${from} zu ${to} wechselt${dur}`,
    when_becomes: (eid, st, dur) => `Wenn ${eid} zu ${st} wird${dur}`,
    when_changes_from: (eid, st, dur) => `Wenn ${eid} von ${st} wechselt${dur}`,
    when_changes_from_to_other: (eid, from, st, dur) =>
      `Wenn ${eid} von ${from} zu etwas anderem als ${st} wechselt${dur}`,
    when_changes_from_other_to: (eid, from, st, dur) =>
      `Wenn ${eid} von etwas anderem als ${from} zu ${st} wechselt${dur}`,
    when_changes_from_other_to_other: (eid, from, st, dur) =>
      `Wenn ${eid} von etwas anderem als ${from} zu etwas anderem als ${st} wechselt${dur}`,
    when_changes_to_other: (eid, st, dur) =>
      `Wenn ${eid} zu etwas anderem als ${st} wechselt${dur}`,
    when_changes_from_other: (eid, st, dur) =>
      `Wenn ${eid} von etwas anderem als ${st} wechselt${dur}`,
    when_changes_state: (eid, dur) => `Wenn ${eid} den Zustand ändert${dur}`,
    for_duration: (d) => ` für ${d}`,
    when_between: (eid, a, b) => `Wenn ${eid} zwischen ${a} und ${b} liegt`,
    when_rises_above: (eid, v) => `Wenn ${eid} über ${v} steigt`,
    when_drops_below: (eid, v) => `Wenn ${eid} unter ${v} fällt`,
    when_value_changes: (eid) => `Wenn sich der Wert von ${eid} ändert`,
    when_ha: (ev) => `Wenn Home Assistant ${ev}`,
    ha_starts: "startet",
    ha_shuts_down: "herunterfährt",
    ha_changes_state: "den Zustand ändert",
    every_seconds: (n) => `Alle ${n} Sekunde${Number(n) === 1 ? "" : "n"}`,
    every_minutes: (n) => `Alle ${n} Minute${Number(n) === 1 ? "" : "n"}`,
    every_hours: (n) => `Alle ${n} Stunde${Number(n) === 1 ? "" : "n"}`,
    on_time_pattern: "Nach einem Zeitmuster",
    when_template_entity: (e) => `Wenn Bedingung für ${e} erfüllt ist`,
    when_template_met: "Wenn eine Template-Bedingung erfüllt ist",
    when_event: (n) => `Wenn ${n} eintritt`,
    when_event_generic: "Wenn ein Ereignis eintritt",
    when_health_raised: "Wenn ein Selora AI-Gesundheitsproblem auftritt",
    when_health_cleared: "Wenn ein Selora AI-Gesundheitsproblem behoben ist",
    when_device_triggered: (t) => `Wenn ein Gerät ${t}`,
    when_named_device: (name, ty) => `Wenn ${name} ${ty}`,
    cond_named_device: (name, ty) => `${name} ${ty}`,
    when_device_is: (t) => `Wenn ein Gerät ${t} ist`,
    triggered: "ausgelöst",
    zone_enters: "betritt",
    zone_leaves: "verlässt",
    when_mqtt_topic: (t) => `Wenn eine Gerätenachricht eintrifft (${t})`,
    when_mqtt: "Wenn eine Gerätenachricht eintrifft",
    when_vision_update: "Wenn Selora Vision mehr über etwas Gesehenes erfährt",
    cond_vision_described: "Die Meldung ist eine Beschreibung",
    cond_vision_camera: (c) => `Gesehen von ${c}`,
    cond_vision_mentions: (l) => `Die Beschreibung erwähnt ${l}`,
    cond_vision_pattern: "Die Beschreibung passt zu einem Muster",
    vision_more: (n) => `${n} weitere`,
    vision_word_except: (w, x) => `${w} (nicht ${x})`,
    when_webhook: "Wenn ein externer Dienst ein Update sendet",
    when_tag: (id) => `Wenn ein Tag gescannt wird${id ? ` (${id})` : ""}`,
    when_geo: "Wenn ein Standort-Update empfangen wird",
    when_calendar: (ev, entity) => `Wenn ein Kalender-${ev} beginnt${entity}`,
    calendar_event: "Ereignis",
    on_entity: (e) => ` auf ${e}`,
    when_trigger_happens: "Wenn dieser Auslöser eintritt",
    cond_is: (eid, st) => `${eid} ist ${st}`,
    cond_between: (eid, a, b) => `${eid} zwischen ${a} und ${b}`,
    cond_above: (eid, v) => `${eid} über ${v}`,
    cond_below: (eid, v) => `${eid} unter ${v}`,
    cond_at_least: (eid, v) => `${eid} mindestens ${v}`,
    cond_at_most: (eid, v) => `${eid} höchstens ${v}`,
    cond_numeric: (eid) => `${eid} numerische Prüfung`,
    cond_after_time: (t) => `nach ${t}`,
    cond_before_time: (t) => `vor ${t}`,
    cond_on_weekday: (d) => `am ${d}`,
    cond_time_window: "Zeitfenster",
    cond_template_true: "Template wird zu wahr ausgewertet",
    and: " und ",
    cond_is_not: (eid, st) => `${eid} ist nicht ${st}`,
    cond_prev_is: (st) => `War vor der Änderung ${st}`,
    cond_prev_is_not: (st) => `War vor der Änderung nicht ${st}`,
    cond_new_is: (st) => `Wechselte zu ${st}`,
    cond_new_is_not: (st) => `Wechselte zu etwas anderem als ${st}`,
    cond_template_on: (list) => `Eigene Prüfung von ${list}`,
    cond_after_sun: (s) => `nach ${s}`,
    cond_sun_window: (a, b) => `zwischen ${a} und ${b}`,
    cond_before_sun: (s) => `vor ${s}`,
    cond_sun_position: "Sonnenposition",
    cond_all: (n) => `Alle ${n} Bedingungen müssen erfüllt sein`,
    cond_any: (n) => `Eine der ${n} Bedingungen ist erfüllt`,
    cond_none: "Keine der Bedingungen ist erfüllt",
    cond_triggered_by: (label) => `Ausgelöst durch „${label}“`,
    cond_at_time: (x) => `um ${x}`,
    cond_in_zone: (eid, z) => `${eid} ist in ${z || "Zone"}`,
    cond_device: "Gerätebedingung",
    notify_quoted: (q) => `Benachrichtigen: „${q}“`,
    notify_target: (tgt, q) => `${tgt} benachrichtigen: „${q}“`,
    notify_via: (tgt) => `Benachrichtigen über ${tgt}`,
    send_notification: "Eine Benachrichtigung senden",
    notify_with: (l) => `Benachrichtigen mit ${l}`,
    notify_target_with: (tgt, l) => `${tgt} benachrichtigen mit ${l}`,
    notify_dynamic: "Eine Benachrichtigung mit berechnetem Text senden",
    notify_target_dynamic: (tgt) =>
      `${tgt} mit berechnetem Text benachrichtigen`,
    ref_event_field: (f) => `dem Feld „${f}“ des Ereignisses`,
    ref_new_state: "dem neuen Zustand",
    ref_old_state: "dem vorherigen Zustand",
    ref_entity_name: "dem Namen der Entität",
    ref_state_of: (e) => `dem Zustand von ${e}`,
    say_quoted: (q) => `Sagen: „${q}“`,
    say_quoted_on: (q, tgt) => `„${q}“ auf ${tgt} sagen`,
    say_with: (l) => `Ansage mit ${l}`,
    say_with_on: (l, tgt) => `Ansage mit ${l} auf ${tgt}`,
    tts_on: (tgt) => `Auf ${tgt} sprechen`,
    tts: "Sprachausgabe",
    action_turn_on: "Einschalten",
    action_turn_off: "Ausschalten",
    action_toggle: "Umschalten",
    action_lock: "Verriegeln",
    action_unlock: "Entriegeln",
    action_open_cover: "Öffnen",
    action_close_cover: "Schließen",
    action_set_temperature: "Temperatur einstellen für",
    action_set_value: "Wert setzen für",
    action_send_command: "Befehl senden an",
    action_reload: "Neu laden",
    extra_brightness: (v) => `auf ${v}%`,
    extra_temp: (v) => `auf ${v}°`,
    action_volume_set: "Lautstärke einstellen für",
    extra_volume: (v) => `auf ${v}`,
    extra_color_temp: (v) => `Farbtemp. ${v}`,
    wait_str: (d) => `${d} warten`,
    wait_parts: (p) => `${p} warten`,
    wait_plain: "Warten",
    wait_until: "Warten bis Bedingung erfüllt ist",
    wait_for_trigger: "Auf Auslöser warten",
    wait_until_event: (what, limit) => `Warten${limit}, bis ${what}`,
    wait_limit: (d) => ` bis zu ${d}`,
    when_prefix: "Wenn ",
    activate_scene: (e) => `Szene aktivieren: ${e}`,
    choose_between: (n) => `Aus ${n} Optionen wählen`,
    if_then: (n) =>
      `Wenn die Bedingungen erfüllt sind, ${n} Aktion${n !== 1 ? "en" : ""} ausführen`,
    if_then_else: (n, m) =>
      `Wenn die Bedingungen erfüllt sind, ${n} Aktion${n !== 1 ? "en" : ""} ausführen, sonst ${m}`,
    repeat_count: (n) => `${n}-mal wiederholen`,
    repeat_while: "Wiederholen solange Bedingung erfüllt ist",
    repeat_until: "Wiederholen bis Bedingung erfüllt ist",
    repeat: "Wiederholen",
    parallel: (n) => `${n} Aktionen parallel ausführen`,
    sequence: (n) => `Eine Sequenz von ${n} Schritten ausführen`,
    set_variables: "Variablen setzen",
    set_variables_list: (list) => `Setzen: ${list}`,
    stop_label: (s) => `Stoppen: ${s}`,
    fire_event: (e) => `Ereignis auslösen: ${e}`,
    automation_step: "Automatisierungsschritt",
    joiner_dot: " · ",
  },
  es: {
    when_time_is: (t) => `Cuando la hora sea ${t}`,
    when_time_is_any: (list) => `Cuando la hora sea ${list}`,
    or: " o ",
    when_it_is: (ev) => `Cuando sea ${ev}`,
    sun_offset: (label, neg, ev) =>
      `${label} ${neg ? "antes" : "después"} ${ev}`,
    sunset: "atardecer",
    sunrise: "amanecer",
    when_turns_on: (eid, dur) => `Cuando ${eid} se encienda${dur}`,
    when_turns_off: (eid, dur) => `Cuando ${eid} se apague${dur}`,
    when_changes_from_to: (eid, from, to, dur) =>
      `Cuando ${eid} cambie de ${from} a ${to}${dur}`,
    when_becomes: (eid, st, dur) => `Cuando ${eid} pase a ${st}${dur}`,
    when_changes_from: (eid, st, dur) => `Cuando ${eid} salga de ${st}${dur}`,
    when_changes_from_to_other: (eid, from, st, dur) =>
      `Cuando ${eid} pase de ${from} a algo distinto de ${st}${dur}`,
    when_changes_from_other_to: (eid, from, st, dur) =>
      `Cuando ${eid} pase de algo distinto de ${from} a ${st}${dur}`,
    when_changes_from_other_to_other: (eid, from, st, dur) =>
      `Cuando ${eid} pase de algo distinto de ${from} a algo distinto de ${st}${dur}`,
    when_changes_to_other: (eid, st, dur) =>
      `Cuando ${eid} pase a algo distinto de ${st}${dur}`,
    when_changes_from_other: (eid, st, dur) =>
      `Cuando ${eid} salga de algo distinto de ${st}${dur}`,
    when_changes_state: (eid, dur) => `Cuando ${eid} cambie de estado${dur}`,
    for_duration: (d) => ` durante ${d}`,
    when_between: (eid, a, b) => `Cuando ${eid} esté entre ${a} y ${b}`,
    when_rises_above: (eid, v) => `Cuando ${eid} supere ${v}`,
    when_drops_below: (eid, v) => `Cuando ${eid} baje de ${v}`,
    when_value_changes: (eid) => `Cuando cambie el valor de ${eid}`,
    when_ha: (ev) => `Cuando Home Assistant ${ev}`,
    ha_starts: "se inicie",
    ha_shuts_down: "se apague",
    ha_changes_state: "cambie de estado",
    every_seconds: (n) => `Cada ${n} segundo${Number(n) === 1 ? "" : "s"}`,
    every_minutes: (n) => `Cada ${n} minuto${Number(n) === 1 ? "" : "s"}`,
    every_hours: (n) => `Cada ${n} hora${Number(n) === 1 ? "" : "s"}`,
    on_time_pattern: "En un patrón temporal",
    when_template_entity: (e) => `Cuando se cumpla la condición de ${e}`,
    when_template_met: "Cuando se cumpla una condición de plantilla",
    when_event: (n) => `Cuando ocurra ${n}`,
    when_event_generic: "Cuando ocurra un evento",
    when_health_raised: "Cuando se detecte un problema de salud de Selora AI",
    when_health_cleared: "Cuando se resuelva un problema de salud de Selora AI",
    when_device_triggered: (t) => `Cuando un dispositivo ${t}`,
    when_named_device: (name, ty) => `Cuando ${name} ${ty}`,
    cond_named_device: (name, ty) => `${name} ${ty}`,
    when_device_is: (t) => `Cuando un dispositivo esté ${t}`,
    triggered: "activado",
    zone_enters: "entra en",
    zone_leaves: "sale de",
    when_mqtt_topic: (t) => `Cuando llegue un mensaje de dispositivo (${t})`,
    when_mqtt: "Cuando llegue un mensaje de dispositivo",
    when_vision_update: "Cuando Selora Vision sabe más de algo que vio",
    cond_vision_described: "La actualización es una descripción",
    cond_vision_camera: (c) => `Visto por ${c}`,
    cond_vision_mentions: (l) => `Su descripción menciona ${l}`,
    cond_vision_pattern: "Su descripción coincide con un patrón",
    vision_more: (n) => `${n} más`,
    vision_word_except: (w, x) => `${w} (no ${x})`,
    when_webhook: "Cuando un servicio externo envíe una actualización",
    when_tag: (id) => `Cuando se escanee una etiqueta${id ? ` (${id})` : ""}`,
    when_geo: "Cuando se reciba una actualización de ubicación",
    when_calendar: (ev, entity) =>
      `Cuando comience un ${ev} de calendario${entity}`,
    calendar_event: "evento",
    on_entity: (e) => ` en ${e}`,
    when_trigger_happens: "Cuando ocurra este disparador",
    cond_is: (eid, st) => `${eid} es ${st}`,
    cond_between: (eid, a, b) => `${eid} entre ${a} y ${b}`,
    cond_above: (eid, v) => `${eid} por encima de ${v}`,
    cond_below: (eid, v) => `${eid} por debajo de ${v}`,
    cond_at_least: (eid, v) => `${eid} al menos ${v}`,
    cond_at_most: (eid, v) => `${eid} como máximo ${v}`,
    cond_numeric: (eid) => `verificación numérica de ${eid}`,
    cond_after_time: (t) => `después de ${t}`,
    cond_before_time: (t) => `antes de ${t}`,
    cond_on_weekday: (d) => `el ${d}`,
    cond_time_window: "Ventana temporal",
    cond_template_true: "La plantilla se evalúa como verdadera",
    and: " y ",
    cond_is_not: (eid, st) => `${eid} no es ${st}`,
    cond_prev_is: (st) => `Era ${st} antes del cambio`,
    cond_prev_is_not: (st) => `No era ${st} antes del cambio`,
    cond_new_is: (st) => `Pasó a ${st}`,
    cond_new_is_not: (st) => `Pasó a algo distinto de ${st}`,
    cond_template_on: (list) => `Comprobación personalizada de ${list}`,
    cond_after_sun: (s) => `después de ${s}`,
    cond_sun_window: (a, b) => `entre ${a} y ${b}`,
    cond_before_sun: (s) => `antes de ${s}`,
    cond_sun_position: "Posición del sol",
    cond_all: (n) => `Las ${n} condiciones deben ser verdaderas`,
    cond_any: (n) => `Cualquiera de las ${n} condiciones es verdadera`,
    cond_none: "Ninguna de las condiciones es verdadera",
    cond_triggered_by: (label) => `Activado por «${label}»`,
    cond_at_time: (x) => `a las ${x}`,
    cond_in_zone: (eid, z) => `${eid} está en ${z || "la zona"}`,
    cond_device: "Condición de dispositivo",
    notify_quoted: (q) => `Notificar: «${q}»`,
    notify_target: (tgt, q) => `Notificar a ${tgt}: «${q}»`,
    notify_via: (tgt) => `Notificar vía ${tgt}`,
    send_notification: "Enviar una notificación",
    notify_with: (l) => `Notificar con ${l}`,
    notify_target_with: (tgt, l) => `Notificar a ${tgt} con ${l}`,
    notify_dynamic: "Enviar una notificación con un mensaje calculado",
    notify_target_dynamic: (tgt) =>
      `Notificar a ${tgt} con un mensaje calculado`,
    ref_event_field: (f) => `el campo «${f}» del evento`,
    ref_new_state: "el nuevo estado",
    ref_old_state: "el estado anterior",
    ref_entity_name: "el nombre de la entidad",
    ref_state_of: (e) => `el estado de ${e}`,
    say_quoted: (q) => `Decir: «${q}»`,
    say_quoted_on: (q, tgt) => `Decir «${q}» en ${tgt}`,
    say_with: (l) => `Decir ${l}`,
    say_with_on: (l, tgt) => `Decir ${l} en ${tgt}`,
    tts_on: (tgt) => `Hablar en ${tgt}`,
    tts: "Síntesis de voz",
    action_turn_on: "Encender",
    action_turn_off: "Apagar",
    action_toggle: "Alternar",
    action_lock: "Bloquear",
    action_unlock: "Desbloquear",
    action_open_cover: "Abrir",
    action_close_cover: "Cerrar",
    action_set_temperature: "Establecer temperatura para",
    action_volume_set: "Establecer volumen para",
    extra_volume: (v) => `a ${v}`,
    action_set_value: "Establecer valor para",
    action_send_command: "Enviar comando a",
    action_reload: "Recargar",
    extra_brightness: (v) => `al ${v}%`,
    extra_temp: (v) => `a ${v}°`,
    extra_color_temp: (v) => `temp. de color ${v}`,
    wait_str: (d) => `Esperar ${d}`,
    wait_parts: (p) => `Esperar ${p}`,
    wait_plain: "Esperar",
    wait_until: "Esperar hasta que se cumpla la condición",
    wait_for_trigger: "Esperar un disparador",
    wait_until_event: (what, limit) => `Esperar${limit} hasta que ${what}`,
    wait_limit: (d) => ` como máximo ${d}`,
    when_prefix: "Cuando ",
    activate_scene: (e) => `Activar escena: ${e}`,
    choose_between: (n) => `Elegir entre ${n} opci${n !== 1 ? "ones" : "ón"}`,
    if_then: (n) =>
      `Si se cumplen las condiciones, ejecutar ${n} acci${n !== 1 ? "ones" : "ón"}`,
    if_then_else: (n, m) =>
      `Si se cumplen las condiciones, ejecutar ${n} acci${n !== 1 ? "ones" : "ón"}; si no, ${m}`,
    repeat_count: (n) => `Repetir ${n} ve${n !== 1 ? "ces" : "z"}`,
    repeat_while: "Repetir mientras la condición sea verdadera",
    repeat_until: "Repetir hasta que la condición sea verdadera",
    repeat: "Repetir",
    parallel: (n) => `Ejecutar ${n} acciones en paralelo`,
    sequence: (n) => `Ejecutar una secuencia de ${n} pasos`,
    set_variables: "Establecer variables",
    set_variables_list: (list) => `Establecer ${list}`,
    stop_label: (s) => `Detener: ${s}`,
    fire_event: (e) => `Disparar evento: ${e}`,
    automation_step: "Paso de automatización",
    joiner_dot: " · ",
  },
  it: {
    when_time_is: (t) => `Quando l'ora è ${t}`,
    when_time_is_any: (list) => `Quando l'ora è ${list}`,
    or: " o ",
    when_it_is: (ev) => `Quando è ${ev}`,
    sun_offset: (label, neg, ev) => `${label} ${neg ? "prima" : "dopo"} ${ev}`,
    sunset: "tramonto",
    sunrise: "alba",
    when_turns_on: (eid, dur) => `Quando ${eid} si accende${dur}`,
    when_turns_off: (eid, dur) => `Quando ${eid} si spegne${dur}`,
    when_changes_from_to: (eid, from, to, dur) =>
      `Quando ${eid} passa da ${from} a ${to}${dur}`,
    when_becomes: (eid, st, dur) => `Quando ${eid} diventa ${st}${dur}`,
    when_changes_from: (eid, st, dur) => `Quando ${eid} esce da ${st}${dur}`,
    when_changes_from_to_other: (eid, from, st, dur) =>
      `Quando ${eid} passa da ${from} a qualcosa diverso da ${st}${dur}`,
    when_changes_from_other_to: (eid, from, st, dur) =>
      `Quando ${eid} passa da qualcosa diverso da ${from} a ${st}${dur}`,
    when_changes_from_other_to_other: (eid, from, st, dur) =>
      `Quando ${eid} passa da qualcosa diverso da ${from} a qualcosa diverso da ${st}${dur}`,
    when_changes_to_other: (eid, st, dur) =>
      `Quando ${eid} passa a qualcosa diverso da ${st}${dur}`,
    when_changes_from_other: (eid, st, dur) =>
      `Quando ${eid} esce da qualcosa diverso da ${st}${dur}`,
    when_changes_state: (eid, dur) => `Quando ${eid} cambia stato${dur}`,
    for_duration: (d) => ` per ${d}`,
    when_between: (eid, a, b) => `Quando ${eid} è tra ${a} e ${b}`,
    when_rises_above: (eid, v) => `Quando ${eid} supera ${v}`,
    when_drops_below: (eid, v) => `Quando ${eid} scende sotto ${v}`,
    when_value_changes: (eid) => `Quando il valore di ${eid} cambia`,
    when_ha: (ev) => `Quando Home Assistant ${ev}`,
    ha_starts: "si avvia",
    ha_shuts_down: "si arresta",
    ha_changes_state: "cambia stato",
    every_seconds: (n) => `Ogni ${n} second${Number(n) === 1 ? "o" : "i"}`,
    every_minutes: (n) => `Ogni ${n} minut${Number(n) === 1 ? "o" : "i"}`,
    every_hours: (n) => `Ogni ${n} or${Number(n) === 1 ? "a" : "e"}`,
    on_time_pattern: "Su uno schema temporale",
    when_template_entity: (e) => `Quando la condizione su ${e} è soddisfatta`,
    when_template_met: "Quando una condizione del modello è soddisfatta",
    when_event: (n) => `Quando ${n} si verifica`,
    when_event_generic: "Quando si verifica un evento",
    when_health_raised:
      "Quando viene rilevato un problema di salute di Selora AI",
    when_health_cleared:
      "Quando un problema di salute di Selora AI viene risolto",
    when_device_triggered: (t) => `Quando un dispositivo ${t}`,
    when_named_device: (name, ty) => `Quando ${name} ${ty}`,
    cond_named_device: (name, ty) => `${name} ${ty}`,
    when_device_is: (t) => `Quando un dispositivo è ${t}`,
    triggered: "attivato",
    zone_enters: "entra in",
    zone_leaves: "esce da",
    when_mqtt_topic: (t) => `Quando arriva un messaggio del dispositivo (${t})`,
    when_mqtt: "Quando arriva un messaggio del dispositivo",
    when_vision_update:
      "Quando Selora Vision scopre di più su qualcosa che ha visto",
    cond_vision_described: "L'aggiornamento è una descrizione",
    cond_vision_camera: (c) => `Visto da ${c}`,
    cond_vision_mentions: (l) => `La descrizione menziona ${l}`,
    cond_vision_pattern: "La descrizione corrisponde a uno schema",
    vision_more: (n) => `altri ${n}`,
    vision_word_except: (w, x) => `${w} (non ${x})`,
    when_webhook: "Quando un servizio esterno invia un aggiornamento",
    when_tag: (id) => `Quando un tag viene scansionato${id ? ` (${id})` : ""}`,
    when_geo: "Quando si riceve un aggiornamento di posizione",
    when_calendar: (ev, entity) =>
      `Quando inizia un ${ev} del calendario${entity}`,
    calendar_event: "evento",
    on_entity: (e) => ` su ${e}`,
    when_trigger_happens: "Quando si verifica questo trigger",
    cond_is: (eid, st) => `${eid} è ${st}`,
    cond_between: (eid, a, b) => `${eid} tra ${a} e ${b}`,
    cond_above: (eid, v) => `${eid} sopra ${v}`,
    cond_below: (eid, v) => `${eid} sotto ${v}`,
    cond_at_least: (eid, v) => `${eid} almeno ${v}`,
    cond_at_most: (eid, v) => `${eid} al massimo ${v}`,
    cond_numeric: (eid) => `verifica numerica di ${eid}`,
    cond_after_time: (t) => `dopo ${t}`,
    cond_before_time: (t) => `prima di ${t}`,
    cond_on_weekday: (d) => `il ${d}`,
    cond_time_window: "Finestra temporale",
    cond_template_true: "Il modello è valutato vero",
    and: " e ",
    cond_is_not: (eid, st) => `${eid} non è ${st}`,
    cond_prev_is: (st) => `Era ${st} prima del cambio`,
    cond_prev_is_not: (st) => `Non era ${st} prima del cambio`,
    cond_new_is: (st) => `È passato a ${st}`,
    cond_new_is_not: (st) => `È passato a qualcosa diverso da ${st}`,
    cond_template_on: (list) => `Verifica personalizzata su ${list}`,
    cond_after_sun: (s) => `dopo ${s}`,
    cond_sun_window: (a, b) => `tra ${a} e ${b}`,
    cond_before_sun: (s) => `prima di ${s}`,
    cond_sun_position: "Posizione del sole",
    cond_all: (n) => `Tutte le ${n} condizioni devono essere vere`,
    cond_any: (n) => `Una delle ${n} condizioni è vera`,
    cond_none: "Nessuna delle condizioni è vera",
    cond_triggered_by: (label) => `Attivato da «${label}»`,
    cond_at_time: (x) => `alle ${x}`,
    cond_in_zone: (eid, z) => `${eid} è in ${z || "zona"}`,
    cond_device: "Condizione del dispositivo",
    notify_quoted: (q) => `Notifica: «${q}»`,
    notify_target: (tgt, q) => `Notifica a ${tgt}: «${q}»`,
    notify_via: (tgt) => `Notifica tramite ${tgt}`,
    send_notification: "Invia una notifica",
    notify_with: (l) => `Notifica con ${l}`,
    notify_target_with: (tgt, l) => `Notifica a ${tgt} con ${l}`,
    notify_dynamic: "Invia una notifica con un messaggio calcolato",
    notify_target_dynamic: (tgt) =>
      `Notifica a ${tgt} con un messaggio calcolato`,
    ref_event_field: (f) => `il campo «${f}» dell'evento`,
    ref_new_state: "il nuovo stato",
    ref_old_state: "lo stato precedente",
    ref_entity_name: "il nome dell'entità",
    ref_state_of: (e) => `lo stato di ${e}`,
    say_quoted: (q) => `Dire: «${q}»`,
    say_quoted_on: (q, tgt) => `Dire «${q}» su ${tgt}`,
    say_with: (l) => `Dire ${l}`,
    say_with_on: (l, tgt) => `Dire ${l} su ${tgt}`,
    tts_on: (tgt) => `Parla su ${tgt}`,
    tts: "Sintesi vocale",
    action_turn_on: "Accendi",
    action_turn_off: "Spegni",
    action_toggle: "Commuta",
    action_lock: "Blocca",
    action_unlock: "Sblocca",
    action_open_cover: "Apri",
    action_close_cover: "Chiudi",
    action_set_temperature: "Imposta temperatura per",
    action_volume_set: "Imposta volume per",
    extra_volume: (v) => `a ${v}`,
    action_set_value: "Imposta valore per",
    action_send_command: "Invia comando a",
    action_reload: "Ricarica",
    extra_brightness: (v) => `al ${v}%`,
    extra_temp: (v) => `a ${v}°`,
    extra_color_temp: (v) => `temp. colore ${v}`,
    wait_str: (d) => `Attendi ${d}`,
    wait_parts: (p) => `Attendi ${p}`,
    wait_plain: "Attendi",
    wait_until: "Attendi finché la condizione non è soddisfatta",
    wait_for_trigger: "Attendi un trigger",
    wait_until_event: (what, limit) => `Attendi${limit} finché ${what}`,
    wait_limit: (d) => ` al massimo ${d}`,
    when_prefix: "Quando ",
    activate_scene: (e) => `Attiva scena: ${e}`,
    choose_between: (n) => `Scegli tra ${n} opzion${n !== 1 ? "i" : "e"}`,
    if_then: (n) =>
      `Se le condizioni sono soddisfatte, esegui ${n} azion${n !== 1 ? "i" : "e"}`,
    if_then_else: (n, m) =>
      `Se le condizioni sono soddisfatte, esegui ${n} azion${n !== 1 ? "i" : "e"}, altrimenti ${m}`,
    repeat_count: (n) => `Ripeti ${n} volt${n !== 1 ? "e" : "a"}`,
    repeat_while: "Ripeti finché la condizione è vera",
    repeat_until: "Ripeti finché la condizione non è vera",
    repeat: "Ripeti",
    parallel: (n) => `Esegui ${n} azioni in parallelo`,
    sequence: (n) => `Esegui una sequenza di ${n} passaggi`,
    set_variables: "Imposta variabili",
    set_variables_list: (list) => `Imposta ${list}`,
    stop_label: (s) => `Ferma: ${s}`,
    fire_event: (e) => `Lancia evento: ${e}`,
    automation_step: "Passo di automazione",
    joiner_dot: " · ",
  },
  nl: {
    when_time_is: (t) => `Wanneer het tijdstip ${t} is`,
    when_time_is_any: (list) => `Wanneer het tijdstip ${list} is`,
    or: " of ",
    when_it_is: (ev) => `Wanneer het ${ev} is`,
    sun_offset: (label, neg, ev) => `${label} ${neg ? "vóór" : "na"} ${ev}`,
    sunset: "zonsondergang",
    sunrise: "zonsopgang",
    when_turns_on: (eid, dur) => `Wanneer ${eid} aangaat${dur}`,
    when_turns_off: (eid, dur) => `Wanneer ${eid} uitgaat${dur}`,
    when_changes_from_to: (eid, from, to, dur) =>
      `Wanneer ${eid} verandert van ${from} naar ${to}${dur}`,
    when_becomes: (eid, st, dur) => `Wanneer ${eid} ${st} wordt${dur}`,
    when_changes_from: (eid, st, dur) =>
      `Wanneer ${eid} van ${st} verandert${dur}`,
    when_changes_from_to_other: (eid, from, st, dur) =>
      `Wanneer ${eid} van ${from} naar iets anders dan ${st} verandert${dur}`,
    when_changes_from_other_to: (eid, from, st, dur) =>
      `Wanneer ${eid} van iets anders dan ${from} naar ${st} verandert${dur}`,
    when_changes_from_other_to_other: (eid, from, st, dur) =>
      `Wanneer ${eid} van iets anders dan ${from} naar iets anders dan ${st} verandert${dur}`,
    when_changes_to_other: (eid, st, dur) =>
      `Wanneer ${eid} iets anders dan ${st} wordt${dur}`,
    when_changes_from_other: (eid, st, dur) =>
      `Wanneer ${eid} van iets anders dan ${st} verandert${dur}`,
    when_changes_state: (eid, dur) =>
      `Wanneer ${eid} van status verandert${dur}`,
    for_duration: (d) => ` gedurende ${d}`,
    when_between: (eid, a, b) => `Wanneer ${eid} tussen ${a} en ${b} is`,
    when_rises_above: (eid, v) => `Wanneer ${eid} boven ${v} stijgt`,
    when_drops_below: (eid, v) => `Wanneer ${eid} onder ${v} zakt`,
    when_value_changes: (eid) => `Wanneer de waarde van ${eid} verandert`,
    when_ha: (ev) => `Wanneer Home Assistant ${ev}`,
    ha_starts: "start",
    ha_shuts_down: "afsluit",
    ha_changes_state: "van status verandert",
    every_seconds: (n) =>
      `Elke ${n} ${Number(n) === 1 ? "seconde" : "seconden"}`,
    every_minutes: (n) => `Elke ${n} ${Number(n) === 1 ? "minuut" : "minuten"}`,
    every_hours: (n) => `Elke ${n} uur`,
    on_time_pattern: "Op een tijdpatroon",
    when_template_entity: (e) => `Wanneer de voorwaarde op ${e} klopt`,
    when_template_met: "Wanneer aan een sjabloonvoorwaarde wordt voldaan",
    when_event: (n) => `Wanneer ${n} gebeurt`,
    when_event_generic: "Wanneer een gebeurtenis plaatsvindt",
    when_health_raised: "Wanneer een Selora AI-gezondheidsprobleem optreedt",
    when_health_cleared:
      "Wanneer een Selora AI-gezondheidsprobleem is opgelost",
    when_device_triggered: (t) => `Wanneer een apparaat ${t}`,
    when_named_device: (name, ty) => `Wanneer ${name} ${ty}`,
    cond_named_device: (name, ty) => `${name} ${ty}`,
    when_device_is: (t) => `Wanneer een apparaat ${t} is`,
    triggered: "geactiveerd",
    zone_enters: "betreedt",
    zone_leaves: "verlaat",
    when_mqtt_topic: (t) => `Wanneer er een apparaatbericht binnenkomt (${t})`,
    when_mqtt: "Wanneer er een apparaatbericht binnenkomt",
    when_vision_update:
      "Wanneer Selora Vision meer te weten komt over iets dat het zag",
    cond_vision_described: "De update is een beschrijving",
    cond_vision_camera: (c) => `Gezien door ${c}`,
    cond_vision_mentions: (l) => `De beschrijving noemt ${l}`,
    cond_vision_pattern: "De beschrijving past bij een patroon",
    vision_more: (n) => `nog ${n}`,
    vision_word_except: (w, x) => `${w} (niet ${x})`,
    when_webhook: "Wanneer een externe service een update stuurt",
    when_tag: (id) => `Wanneer een tag wordt gescand${id ? ` (${id})` : ""}`,
    when_geo: "Wanneer er een locatie-update binnenkomt",
    when_calendar: (ev, entity) => `Wanneer een agenda-${ev} begint${entity}`,
    calendar_event: "gebeurtenis",
    on_entity: (e) => ` op ${e}`,
    when_trigger_happens: "Wanneer deze trigger optreedt",
    cond_is: (eid, st) => `${eid} is ${st}`,
    cond_between: (eid, a, b) => `${eid} tussen ${a} en ${b}`,
    cond_above: (eid, v) => `${eid} boven ${v}`,
    cond_below: (eid, v) => `${eid} onder ${v}`,
    cond_at_least: (eid, v) => `${eid} minstens ${v}`,
    cond_at_most: (eid, v) => `${eid} hoogstens ${v}`,
    cond_numeric: (eid) => `${eid} numerieke controle`,
    cond_after_time: (t) => `na ${t}`,
    cond_before_time: (t) => `vóór ${t}`,
    cond_on_weekday: (d) => `op ${d}`,
    cond_time_window: "Tijdvenster",
    cond_template_true: "Sjabloon evalueert naar waar",
    and: " en ",
    cond_is_not: (eid, st) => `${eid} is niet ${st}`,
    cond_prev_is: (st) => `Was ${st} vóór de wijziging`,
    cond_prev_is_not: (st) => `Was niet ${st} vóór de wijziging`,
    cond_new_is: (st) => `Veranderde naar ${st}`,
    cond_new_is_not: (st) => `Veranderde naar iets anders dan ${st}`,
    cond_template_on: (list) => `Eigen controle op ${list}`,
    cond_after_sun: (s) => `na ${s}`,
    cond_sun_window: (a, b) => `tussen ${a} en ${b}`,
    cond_before_sun: (s) => `vóór ${s}`,
    cond_sun_position: "Zonpositie",
    cond_all: (n) => `Alle ${n} voorwaarden moeten waar zijn`,
    cond_any: (n) => `Eén van de ${n} voorwaarden is waar`,
    cond_none: "Geen van de voorwaarden is waar",
    cond_triggered_by: (label) => `Geactiveerd door „${label}”`,
    cond_at_time: (x) => `om ${x}`,
    cond_in_zone: (eid, z) => `${eid} bevindt zich in ${z || "zone"}`,
    cond_device: "Apparaatvoorwaarde",
    notify_quoted: (q) => `Melding: „${q}”`,
    notify_target: (tgt, q) => `${tgt} melden: „${q}”`,
    notify_via: (tgt) => `Melden via ${tgt}`,
    send_notification: "Een melding sturen",
    notify_with: (l) => `Melden met ${l}`,
    notify_target_with: (tgt, l) => `${tgt} melden met ${l}`,
    notify_dynamic: "Een melding sturen met een berekend bericht",
    notify_target_dynamic: (tgt) => `${tgt} melden met een berekend bericht`,
    ref_event_field: (f) => `het veld „${f}” van de gebeurtenis`,
    ref_new_state: "de nieuwe status",
    ref_old_state: "de vorige status",
    ref_entity_name: "de naam van de entiteit",
    ref_state_of: (e) => `de status van ${e}`,
    say_quoted: (q) => `Zeggen: „${q}”`,
    say_quoted_on: (q, tgt) => `„${q}” zeggen op ${tgt}`,
    say_with: (l) => `Zeggen: ${l}`,
    say_with_on: (l, tgt) => `Zeggen op ${tgt}: ${l}`,
    tts_on: (tgt) => `Spreken op ${tgt}`,
    tts: "Tekst-naar-spraak",
    action_turn_on: "Aanzetten",
    action_turn_off: "Uitzetten",
    action_toggle: "Omschakelen",
    action_lock: "Vergrendelen",
    action_unlock: "Ontgrendelen",
    action_open_cover: "Openen",
    action_close_cover: "Sluiten",
    action_set_temperature: "Temperatuur instellen voor",
    action_set_value: "Waarde instellen voor",
    action_send_command: "Commando sturen naar",
    action_reload: "Opnieuw laden",
    extra_brightness: (v) => `op ${v}%`,
    extra_temp: (v) => `naar ${v}°`,
    action_volume_set: "Volume instellen voor",
    extra_volume: (v) => `naar ${v}`,
    extra_color_temp: (v) => `kleurtemp. ${v}`,
    wait_str: (d) => `Wacht ${d}`,
    wait_parts: (p) => `Wacht ${p}`,
    wait_plain: "Wacht",
    wait_until: "Wacht tot aan de voorwaarde is voldaan",
    wait_for_trigger: "Wacht op een trigger",
    wait_until_event: (what, limit) => `Wacht${limit} tot ${what}`,
    wait_limit: (d) => ` maximaal ${d}`,
    when_prefix: "Wanneer ",
    activate_scene: (e) => `Scène activeren: ${e}`,
    choose_between: (n) => `Kies tussen ${n} ${n !== 1 ? "opties" : "optie"}`,
    if_then: (n) =>
      `Als aan de voorwaarden is voldaan, voer ${n} ${n !== 1 ? "acties" : "actie"} uit`,
    if_then_else: (n, m) =>
      `Als aan de voorwaarden is voldaan, voer ${n} ${n !== 1 ? "acties" : "actie"} uit, anders ${m}`,
    repeat_count: (n) => `Herhaal ${n} ${n !== 1 ? "keer" : "keer"}`,
    repeat_while: "Herhaal zolang de voorwaarde geldt",
    repeat_until: "Herhaal totdat de voorwaarde wordt voldaan",
    repeat: "Herhalen",
    parallel: (n) => `Voer ${n} acties parallel uit`,
    sequence: (n) => `Voer een reeks van ${n} stappen uit`,
    set_variables: "Variabelen instellen",
    set_variables_list: (list) => `Instellen: ${list}`,
    stop_label: (s) => `Stop: ${s}`,
    fire_event: (e) => `Gebeurtenis afvuren: ${e}`,
    automation_step: "Automatiseringsstap",
    joiner_dot: " · ",
  },
  hu: {
    when_time_is: (t) => `Amikor az idő ${t}`,
    when_time_is_any: (list) => `Amikor az idő ${list}`,
    or: " vagy ",
    when_it_is: (ev) => `Amikor ${ev} van`,
    sun_offset: (label, neg, ev) => `${label} ${neg ? "előtt" : "után"} ${ev}`,
    sunset: "napnyugta",
    sunrise: "napkelte",
    when_turns_on: (eid, dur) => `Amikor ${eid} bekapcsol${dur}`,
    when_turns_off: (eid, dur) => `Amikor ${eid} kikapcsol${dur}`,
    when_changes_from_to: (eid, from, to, dur) =>
      `Amikor ${eid} ${from}-ról ${to}-ra vált${dur}`,
    when_becomes: (eid, st, dur) => `Amikor ${eid} ${st} lesz${dur}`,
    when_changes_from: (eid, st, dur) =>
      `Amikor ${eid} ${st} állapotból változik${dur}`,
    when_changes_from_to_other: (eid, from, st, dur) =>
      `Amikor ${eid} ${from} állapotból ${st}-tól eltérőre változik${dur}`,
    when_changes_from_other_to: (eid, from, st, dur) =>
      `Amikor ${eid} ${from}-tól eltérőről ${st} állapotba változik${dur}`,
    when_changes_from_other_to_other: (eid, from, st, dur) =>
      `Amikor ${eid} ${from}-tól eltérőről ${st}-tól eltérőre változik${dur}`,
    when_changes_to_other: (eid, st, dur) =>
      `Amikor ${eid} ${st}-tól eltérőre változik${dur}`,
    when_changes_from_other: (eid, st, dur) =>
      `Amikor ${eid} ${st}-tól eltérőről változik${dur}`,
    when_changes_state: (eid, dur) => `Amikor ${eid} állapotot vált${dur}`,
    for_duration: (d) => ` ${d}-ig`,
    when_between: (eid, a, b) => `Amikor ${eid} ${a} és ${b} között van`,
    when_rises_above: (eid, v) => `Amikor ${eid} ${v} fölé emelkedik`,
    when_drops_below: (eid, v) => `Amikor ${eid} ${v} alá esik`,
    when_value_changes: (eid) => `Amikor ${eid} értéke változik`,
    when_ha: (ev) => `Amikor a Home Assistant ${ev}`,
    ha_starts: "elindul",
    ha_shuts_down: "leáll",
    ha_changes_state: "állapotot vált",
    every_seconds: (n) => `Minden ${n} másodperc`,
    every_minutes: (n) => `Minden ${n} perc`,
    every_hours: (n) => `Minden ${n} óra`,
    on_time_pattern: "Időminta szerint",
    when_template_entity: (e) => `Amikor a ${e} feltétel teljesül`,
    when_template_met: "Amikor egy sablonfeltétel teljesül",
    when_event: (n) => `Amikor ${n} történik`,
    when_event_generic: "Amikor egy esemény történik",
    when_health_raised: "Amikor Selora AI állapotprobléma jelentkezik",
    when_health_cleared: "Amikor egy Selora AI állapotprobléma megszűnik",
    when_device_triggered: (t) => `Amikor egy eszköz ${t}`,
    when_named_device: (name, ty) => `Amikor ${name} ${ty}`,
    cond_named_device: (name, ty) => `${name} ${ty}`,
    when_device_is: (t) => `Amikor egy eszköz ${t}`,
    triggered: "kiváltódik",
    zone_enters: "belép ide:",
    zone_leaves: "elhagyja ezt:",
    when_mqtt_topic: (t) => `Amikor eszközüzenet érkezik (${t})`,
    when_mqtt: "Amikor eszközüzenet érkezik",
    when_vision_update:
      "Amikor a Selora Vision többet tud meg valamiről, amit látott",
    cond_vision_described: "A frissítés egy leírás",
    cond_vision_camera: (c) => `Látta: ${c}`,
    cond_vision_mentions: (l) => `A leírás említi: ${l}`,
    cond_vision_pattern: "A leírás egy mintára illeszkedik",
    vision_more: (n) => `még ${n}`,
    vision_word_except: (w, x) => `${w} (nem ${x})`,
    when_webhook: "Amikor egy külső szolgáltatás frissítést küld",
    when_tag: (id) => `Amikor egy címkét beolvasnak${id ? ` (${id})` : ""}`,
    when_geo: "Amikor helyfrissítés érkezik",
    when_calendar: (ev, entity) =>
      `Amikor egy naptári ${ev} elkezdődik${entity}`,
    calendar_event: "esemény",
    on_entity: (e) => ` itt: ${e}`,
    when_trigger_happens: "Amikor ez a trigger bekövetkezik",
    cond_is: (eid, st) => `${eid} értéke ${st}`,
    cond_between: (eid, a, b) => `${eid} ${a} és ${b} között`,
    cond_above: (eid, v) => `${eid} ${v} fölött`,
    cond_below: (eid, v) => `${eid} ${v} alatt`,
    cond_at_least: (eid, v) => `${eid} legalább ${v}`,
    cond_at_most: (eid, v) => `${eid} legfeljebb ${v}`,
    cond_numeric: (eid) => `${eid} numerikus ellenőrzés`,
    cond_after_time: (t) => `${t} után`,
    cond_before_time: (t) => `${t} előtt`,
    cond_on_weekday: (d) => `${d} napokon`,
    cond_time_window: "Időablak",
    cond_template_true: "A sablon igaznak értékelődik",
    and: " és ",
    cond_is_not: (eid, st) => `${eid} értéke nem ${st}`,
    cond_prev_is: (st) => `A változás előtt ${st} volt`,
    cond_prev_is_not: (st) => `A változás előtt nem ${st} volt`,
    cond_new_is: (st) => `${st} lett`,
    cond_new_is_not: (st) => `${st}-tól eltérő lett`,
    cond_template_on: (list) => `Egyéni ellenőrzés: ${list}`,
    cond_after_sun: (s) => `${s} után`,
    cond_sun_window: (a, b) => `${a} és ${b} között`,
    cond_before_sun: (s) => `${s} előtt`,
    cond_sun_position: "Nappozíció",
    cond_all: (n) => `Mind a ${n} feltételnek igaznak kell lennie`,
    cond_any: (n) => `A ${n} feltétel egyike igaz`,
    cond_none: "Egyik feltétel sem igaz",
    cond_triggered_by: (label) => `Kiváltotta: „${label}”`,
    cond_at_time: (x) => `${x}-kor`,
    cond_in_zone: (eid, z) => `${eid} itt: ${z || "zóna"}`,
    cond_device: "Eszközfeltétel",
    notify_quoted: (q) => `Értesítés: „${q}”`,
    notify_target: (tgt, q) => `${tgt} értesítése: „${q}”`,
    notify_via: (tgt) => `Értesítés ${tgt} útján`,
    send_notification: "Értesítés küldése",
    notify_with: (l) => `Értesítés: ${l}`,
    notify_target_with: (tgt, l) => `${tgt} értesítése: ${l}`,
    notify_dynamic: "Értesítés küldése számított üzenettel",
    notify_target_dynamic: (tgt) => `${tgt} értesítése számított üzenettel`,
    ref_event_field: (f) => `az esemény „${f}” mezője`,
    ref_new_state: "az új állapot",
    ref_old_state: "az előző állapot",
    ref_entity_name: "az entitás neve",
    ref_state_of: (e) => `${e} állapota`,
    say_quoted: (q) => `Mondás: „${q}”`,
    say_quoted_on: (q, tgt) => `„${q}” bemondása itt: ${tgt}`,
    say_with: (l) => `Bemondás: ${l}`,
    say_with_on: (l, tgt) => `Bemondás itt: ${tgt}: ${l}`,
    tts_on: (tgt) => `Felolvasás itt: ${tgt}`,
    tts: "Szövegfelolvasás",
    action_turn_on: "Bekapcsolás",
    action_turn_off: "Kikapcsolás",
    action_toggle: "Átkapcsolás",
    action_lock: "Zárolás",
    action_unlock: "Feloldás",
    action_open_cover: "Nyitás",
    action_close_cover: "Zárás",
    action_set_temperature: "Hőmérséklet beállítása:",
    action_set_value: "Érték beállítása:",
    action_send_command: "Parancs küldése:",
    action_reload: "Újratöltés",
    extra_brightness: (v) => `${v}%-on`,
    extra_temp: (v) => `${v}°-ra`,
    action_volume_set: "Hangerő beállítása:",
    extra_volume: (v) => `${v}`,
    extra_color_temp: (v) => `színhőmérséklet ${v}`,
    wait_str: (d) => `Várakozás: ${d}`,
    wait_parts: (p) => `Várakozás: ${p}`,
    wait_plain: "Várakozás",
    wait_until: "Várakozás, amíg a feltétel teljesül",
    wait_for_trigger: "Várakozás triggerre",
    wait_until_event: (what, limit) => `Várakozás${limit}, amíg ${what}`,
    wait_limit: (d) => ` legfeljebb ${d}`,
    when_prefix: "Amikor ",
    activate_scene: (e) => `Jelenet aktiválása: ${e}`,
    choose_between: (n) => `Választás ${n} opció közül`,
    if_then: (n) => `Ha a feltételek teljesülnek, ${n} művelet futtatása`,
    if_then_else: (n, m) =>
      `Ha a feltételek teljesülnek, ${n} művelet futtatása, egyébként ${m}`,
    repeat_count: (n) => `Ismétlés ${n}-szor`,
    repeat_while: "Ismétlés, amíg a feltétel fennáll",
    repeat_until: "Ismétlés, amíg a feltétel teljesül",
    repeat: "Ismétlés",
    parallel: (n) => `${n} művelet párhuzamos futtatása`,
    sequence: (n) => `${n} lépéses szekvencia futtatása`,
    set_variables: "Változók beállítása",
    set_variables_list: (list) => `Beállítás: ${list}`,
    stop_label: (s) => `Megállítás: ${s}`,
    fire_event: (e) => `Esemény kiváltása: ${e}`,
    automation_step: "Automatizmus lépése",
    joiner_dot: " · ",
  },
};

function _phrases(hass) {
  const lang = String(hass?.language || "en")
    .toLowerCase()
    .split("-")[0];
  return PHRASES[lang] || PHRASES.en;
}

function _val(phrases, key, ...args) {
  const v = phrases[key];
  if (v === undefined) return PHRASES.en[key];
  return typeof v === "function" ? v(...args) : v;
}

// Resolve a device trigger/condition's device_id to its display name via
// the device registry the frontend ships on `hass.devices`. Returns null
// when the registry (or the device) isn't available, so callers can fall
// back to the generic "a device" phrasing.
function _deviceName(hass, deviceId) {
  if (!deviceId) return null;
  const dev = hass?.devices?.[String(deviceId)];
  return dev?.name_by_user || dev?.name || null;
}

// The speakers a TTS action plays on. `tts.speak` names them in
// `media_player_entity_id` and targets the TTS ENGINE (`tts.piper`), while a
// legacy `tts.*_say` service puts the speaker in `entity_id` — so only
// media_player ids are kept, whichever field carried them.
function _ttsMediaPlayers(item) {
  const out = [];
  for (const v of [
    item.data?.media_player_entity_id,
    item.target?.entity_id,
    item.data?.entity_id,
  ].flatMap((x) => (x == null ? [] : Array.isArray(x) ? x : [x]))) {
    if (
      typeof v === "string" &&
      v.startsWith("media_player.") &&
      !out.includes(v)
    )
      out.push(v);
  }
  return out;
}

// HA names a companion app's notify service `mobile_app_<slugified device
// name>`, so the phone is recoverable from the registry hass ships.
function _slug(s) {
  return String(s)
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
}

// Only devices the companion app registered are candidates: a light or a
// speaker can share the phone's name, and linking it would open the wrong page.
function _isMobileAppDevice(dev) {
  return (dev.identifiers || []).some(
    (i) => Array.isArray(i) && i[0] === "mobile_app",
  );
}

function _mobileAppDevice(hass, svcName) {
  if (!svcName.startsWith("mobile_app_")) return null;
  const slug = svcName.slice("mobile_app_".length);
  for (const [id, dev] of Object.entries(hass?.devices || {})) {
    if (!dev || !_isMobileAppDevice(dev)) continue;
    if (
      _slug(dev.name || "") === slug ||
      _slug(dev.name_by_user || "") === slug
    )
      return { deviceId: id, name: dev.name_by_user || dev.name };
  }
  return null;
}

// Filters that only reshape a value, so `{{ trigger.event.data.title | trim }}`
// still names the title.
const _COSMETIC_FILTER =
  /^\s*(?:trim|title|upper|lower|capitalize|string|default\([^()]*\))\s*$/;

function _templateRefExpr(expr) {
  const [head, ...filters] = String(expr).split("|");
  if (!filters.every((f) => _COSMETIC_FILTER.test(f))) return null;
  return head.trim();
}

// What one template expression reads, in words: the trigger fields a
// notification quotes, and `states('…')`. Anything else is not guessed at.
function _templateRefLabel(hass, expr, t) {
  const e = _templateRefExpr(expr);
  if (!e) return null;
  let m = e.match(/^trigger\.event\.data(?:\.(\w+)|\[['"](\w+)['"]\])$/);
  if (m) return t("ref_event_field", humanizeToken(m[1] || m[2]).toLowerCase());
  if (e === "trigger.to_state.state") return t("ref_new_state");
  if (e === "trigger.from_state.state") return t("ref_old_state");
  if (
    /^trigger\.(?:to_state|from_state)\.(?:name|attributes\.friendly_name)$/.test(
      e,
    )
  )
    return t("ref_entity_name");
  m = e.match(/^states\(\s*['"]([\w.]+)['"]\s*\)$/);
  if (m) return t("ref_state_of", fmtEntity(hass, m[1]));
  return null;
}

// The short stand-in for a template inside literal text: "Door [name] opened".
function _templatePlaceholder(hass, expr) {
  const e = _templateRefExpr(expr);
  const m = e && e.match(/^states\(\s*['"]([\w.]+)['"]\s*\)$/);
  if (m) return `[${fmtEntity(hass, m[1])}]`;
  if (e && /^[\w.]+$/.test(e))
    return `[${humanizeToken(e.split(".").pop()).toLowerCase()}]`;
  return "…";
}

// Our own bus events (const.py EVENT_HEALTH_ISSUE_*), named as the homeowner
// knows them instead of "When selora ai health issue raised happens".
const _KNOWN_EVENT_KEYS = new Map([
  ["selora_ai_health_issue_raised", "when_health_raised"],
  ["selora_ai_health_issue_cleared", "when_health_cleared"],
]);

const _TEMPLATE_RE = /\{\{-?([\s\S]*?)-?\}\}/g;

// How a text field that may hold Jinja reads in a flow chip. Quoting the raw
// `{{ trigger.event.data.title }}` showed the template, not what it sends:
//   {kind: "text", text}  plain text, or literal text with each template as a
//                         short placeholder;
//   {kind: "ref", label}  the whole text is one template we can name;
//   {kind: "dynamic"}     the whole text is computed in a way we can't name.
function _describeTextField(hass, value, t) {
  if (value == null || value === "") return null;
  const s = String(value);
  if (!/\{\{|\{%/.test(s)) return { kind: "text", text: s };
  if (s.includes("{%")) return { kind: "dynamic" };
  const literal = s.replace(_TEMPLATE_RE, "").trim();
  if (!literal) {
    const parts = [...s.matchAll(_TEMPLATE_RE)];
    const label =
      parts.length === 1 ? _templateRefLabel(hass, parts[0][1], t) : null;
    return label ? { kind: "ref", label } : { kind: "dynamic" };
  }
  const text = s
    .replace(_TEMPLATE_RE, (_, inner) => _templatePlaceholder(hass, inner))
    .replace(/\s+/g, " ")
    .trim();
  return { kind: "text", text };
}

function _truncate(text, max) {
  return max && text.length > max ? text.slice(0, max - 3) + "…" : text;
}

// A notification's chip: the title if it says something, else the message.
function _notifyLabel(hass, t, target, data, msgMax) {
  const fields = [
    _describeTextField(hass, data?.title, t),
    _describeTextField(hass, data?.message, t),
  ];
  const idx = fields.findIndex((f) => f && f.kind !== "dynamic");
  if (idx >= 0) {
    const f = fields[idx];
    if (f.kind === "ref")
      return target
        ? t("notify_target_with", target, f.label)
        : t("notify_with", f.label);
    const quoted = idx === 1 ? _truncate(f.text, msgMax) : f.text;
    return target
      ? t("notify_target", target, quoted)
      : t("notify_quoted", quoted);
  }
  if (fields.some(Boolean))
    return target ? t("notify_target_dynamic", target) : t("notify_dynamic");
  return target ? t("notify_via", target) : t("send_notification");
}

// Who a notify action reaches, or null when the service names no one in
// particular. `notify.notify` is HA's default service: rendering its name
// produced "Notify Notify: …". `notify.send_message` addresses notify
// ENTITIES through `target`, and a mobile_app service resolves to its phone.
function _notifyTargetName(hass, item, svcName, lang) {
  if (svcName === "notify") return null;
  if (svcName === "send_message") {
    const ids = item.target?.entity_id ?? item.data?.entity_id;
    return ids ? fmtEntities(hass, ids, lang) : null;
  }
  const phone = _mobileAppDevice(hass, svcName);
  if (phone) return phone.name;
  return humanizeToken(svcName.replace(/^mobile_app_/, ""));
}

// HA assigns a trigger without an explicit `id` its zero-based index as the
// default id, so a `condition: trigger` may reference "0", "1", … Resolve a
// trigger's effective id the same way so those conditions still match.
function _triggerEffectiveId(tr, index) {
  return tr?.id != null ? String(tr.id) : String(index);
}

// A state/numeric_state trigger listing several entities fires when ANY of
// them changes, so their names join with "or" — unlike conditions, where a
// list means every entity must match and fmtEntities' "and" is correct.
function _entityNamesOr(hass, val, t) {
  const arr = asArray(val);
  if (arr.length <= 1) return fmtEntity(hass, arr[0]);
  const names = arr.map((e) => fmtEntity(hass, e));
  return names.slice(0, -1).join(", ") + t("or") + names[names.length - 1];
}

// Same joiner for state values. HA allows `to:` / `from:` / `not_to` / `not_from`
// to be a list; passing that straight to fmtState stringifies the array, so
// `to: [home, not_home]` rendered as the single token "home,not home".
function _statesOr(val, lang, t) {
  if (val == null) return null;
  const arr = asArray(val);
  if (!arr.length) return null;
  const names = arr.map((s) => fmtState(s, lang)).filter(Boolean);
  if (!names.length) return null;
  if (names.length === 1) return names[0];
  return names.slice(0, -1).join(", ") + t("or") + names[names.length - 1];
}

// One comparison clause: an optionally-parenthesized states()/state_attr()
// reference, optional type-conversion filter chain, a numeric operator, and
// a number — anchored so it matches the WHOLE clause, nothing partial.
// Only `int` / `float` are allowed in the filter chain: they preserve the
// comparison's meaning. Value-transforming filters (abs, round, +/-, etc.)
// would change which values satisfy the check, so a clause using one fails
// to match here and falls back to the generic template description.
// Groups: 1 states-entity, 2 state_attr-entity, 3 attr, 4 operator, 5 number.
const _CLAUSE_RE =
  /^\(?\s*(?:states\(\s*['"]([^'"]+)['"]\s*\)|state_attr\(\s*['"]([^'"]+)['"]\s*,\s*['"]([^'"]+)['"]\s*\))(?:\s*\|\s*(?:int|float)\b(?:\([^()]*\))?)*\s*\)?\s*(<=?|>=?)\s*(-?\d+(?:\.\d+)?)\s*$/;

// Whole template is exactly is_state('entity', 'state').
const _IS_STATE_RE =
  /^is_state\(\s*['"]([^'"]+)['"]\s*,\s*['"]([^'"]+)['"]\s*\)$/;

// Turn the comparison templates LLMs routinely emit into the same phrases a
// native numeric_state / state condition would get, instead of the opaque
// "Template evaluates to true":
//   is_state('light.x', 'on')                          → "X is on"
//   state_attr('cover.x', 'current_position') >= 45
//     and state_attr(...) <= 55                        → "X current position between 45 and 55"
//   states('sensor.x') | float > 20                    → "X above 20"
// Returns null (→ caller falls back to "Template evaluates to true") unless
// the ENTIRE template is one of the supported affirmative shapes. Partial,
// negated ("not is_state(...)"), disjunctive, or mixed-entity expressions
// bail out rather than render a description that inverts or drops meaning.
function _describeComparisonTemplate(hass, template, t, lang) {
  const inner = String(template || "")
    .replace(/^\s*\{\{-?/, "")
    .replace(/-?\}\}\s*$/, "")
    .trim();
  if (!inner) return null;

  // Negation / disjunction / conditionals can't be rendered with the
  // affirmative phrasing below without changing meaning — bail.
  if (/\b(not|or|if|else)\b/.test(inner)) return null;

  const isState = inner.match(_IS_STATE_RE);
  if (isState)
    return t(
      "cond_is",
      fmtEntity(hass, isState[1]),
      fmtState(isState[2], lang),
    );

  // Otherwise the whole template must be one or two numeric comparisons,
  // joined by "and", on the SAME entity reference (a range). Every clause
  // must parse completely; a differing entity or a repeated bound bails.
  const clauses = inner.split(/\s+and\s+/);
  if (clauses.length > 2) return null;
  let refKey = null;
  let entityId = null;
  let attr = null;
  let above = null;
  let aboveIncl = false;
  let below = null;
  let belowIncl = false;
  for (const clause of clauses) {
    const m = clause.match(_CLAUSE_RE);
    if (!m) return null;
    const eid = m[1] ?? m[2];
    const key = `${eid}|${m[3] ?? ""}`;
    if (refKey == null) {
      refKey = key;
      entityId = eid;
      attr = m[3] ?? null;
    } else if (key !== refKey) {
      return null;
    }
    const inclusive = m[4].includes("=");
    if (m[4][0] === ">") {
      if (above != null) return null;
      above = m[5];
      aboveIncl = inclusive;
    } else {
      if (below != null) return null;
      below = m[5];
      belowIncl = inclusive;
    }
  }
  if (!entityId) return null;
  const name = fmtEntity(hass, entityId);
  const subject = attr ? `${name} ${humanizeToken(attr).toLowerCase()}` : name;
  // Preserve the operator's inclusivity — at the boundary value, "above 45"
  // is the opposite verdict from ">= 45", so `>=`/`<=` render as
  // "at least" / "at most". "between A and B" reads as inclusive of both
  // ends, so it's only accurate for `>= … <=`; strict or mixed ranges would
  // differ at a boundary, so they fall back to the generic template text
  // rather than claim an inclusivity they don't have.
  if (above != null && below != null)
    return aboveIncl && belowIncl
      ? t("cond_between", subject, above, below)
      : null;
  if (above != null)
    return t(aboveIncl ? "cond_at_least" : "cond_above", subject, above);
  if (below != null)
    return t(belowIncl ? "cond_at_most" : "cond_below", subject, below);
  return null;
}

// Whether a template condition gets a concrete description (vs falling back
// to the generic "Template evaluates to true"). Runs the real parser with
// throwaway hass/phrase args so the two can never drift — only the null vs
// non-null verdict matters here, not the produced text. Used to decide
// whether a template's entities are actually shown in the chart.
function _templateHasConcreteDescription(template) {
  return (
    _describeComparisonTemplate(null, template, () => "x", undefined) != null ||
    _templateClauses(template) != null
  );
}

function _templateInner(template) {
  return String(template || "")
    .replace(/^\s*\{\{-?/, "")
    .replace(/-?\}\}\s*$/, "")
    .trim();
}

// Split a Jinja expression on its top-level `joiner`s (`and` / `or`),
// skipping quoted text and anything inside brackets. Null when another
// top-level `and` / `or` / `if` / `else` makes it more than that one list.
function _splitTopLevel(expr, joiner) {
  const parts = [];
  let depth = 0;
  let quote = null;
  let start = 0;
  for (let i = 0; i < expr.length; i++) {
    const c = expr[i];
    if (quote) {
      if (c === quote) quote = null;
      continue;
    }
    if (c === "'" || c === '"') quote = c;
    else if ("([{".includes(c)) depth++;
    else if (")]}".includes(c)) depth--;
    else if (depth === 0) {
      const word = expr.slice(i).match(/^\s(and|or|if|else)\s/);
      if (!word) continue;
      if (word[1] !== joiner) return null;
      parts.push(expr.slice(start, i).trim());
      i += word[0].length - 1;
      start = i + 1;
    }
  }
  if (quote || depth !== 0) return null;
  parts.push(expr.slice(start).trim());
  return parts;
}

function _splitTopLevelAnd(expr) {
  return _splitTopLevel(expr, "and");
}

// `( … )` around the whole expression, and only then: `(a) and (b)` keeps its
// brackets.
function _unwrapParens(expr) {
  let e = expr.trim();
  while (e.startsWith("(") && e.endsWith(")")) {
    const inner = e.slice(1, -1);
    let depth = 0;
    let quote = null;
    let wraps = true;
    for (const c of inner) {
      if (quote) {
        if (c === quote) quote = null;
      } else if (c === "'" || c === '"') quote = c;
      else if ("([{".includes(c)) depth++;
      else if (")]}".includes(c) && --depth < 0) {
        wraps = false;
        break;
      }
    }
    if (!wraps) break;
    e = inner.trim();
  }
  return e;
}

// Selora Vision (Frigate) posts what it learns about a tracked object on
// `<topic_prefix>/tracked_object_update`: the camera, and for a `description`
// update the text its GenAI wrote. An automation that reacts to one reads
// `trigger.payload_json`.
const _VISION_TOPIC_RE = /^[^/#+]+\/tracked_object_update$/;
// The description, through the filters that only make a match safe or
// case-blind: `(trigger.payload_json.description | default('') | lower)`.
const _VISION_DESC = String.raw`\(?\s*trigger\.payload_json\.description(?:\s*\|\s*(?:default\([^()]*\)|lower|string|trim))*\s*\)?`;
const _VISION_SEARCH_RES = [
  new RegExp(
    String.raw`^${_VISION_DESC}\s+is\s+(?:search|match)\(\s*(['"])(.*)\1\s*(?:,\s*ignorecase\s*=\s*\w+\s*)?\)$`,
    "s",
  ),
  new RegExp(
    String.raw`^${_VISION_DESC}\s*\|\s*regex_(?:search|match)\(\s*(['"])(.*)\1\s*(?:,\s*ignorecase\s*=\s*\w+\s*)?\)$`,
    "s",
  ),
];
const _VISION_IN_RE = new RegExp(
  String.raw`^['"]([^'"]+)['"]\s+in\s+${_VISION_DESC}$`,
);
const _VISION_WORD_RE = /^[\p{L}\p{N}][\p{L}\p{N}' -]*$/u;

// The words a pattern looks for, when it is only a list of them:
// `\b(package|parcels?)\b|\bbox(es)?\b(?! truck)` → package, parcel, and box
// where it is not "box truck". Word boundaries and plural endings are
// dropped; a negative lookahead after a word is kept with that alternative,
// since it limits only that match. Anything else (a character class, a
// wildcard, another optional part or lookaround, a group with letters around
// it like `deliver(y|ed)` or `(box|bag)es`) gives null, so the chart says the
// description matches a pattern rather than misquote it.
function _patternWords(pattern) {
  const p = String(pattern)
    .replace(/\\+b/g, "")
    .replace(/\(\?:/g, "(")
    .replace(/\((?:e?s)\)\?|s\?/g, "")
    .replace(/\(\?!(\s*[\p{L}\p{N}][\p{L}\p{N} ]*)\)/gu, "~$1~");
  if (p.includes("(?")) return null;
  if (/[\p{L}\p{N}~)]\(|\)[\p{L}\p{N}~(]/u.test(p)) return null;
  const alts = [];
  for (const raw of p.replace(/[()]/g, "").split("|")) {
    const m = raw.trim().match(/^([^~]+?)(?:~([^~]+)~)?$/);
    if (!m) return null;
    const word = m[1].trim().replace(/\s+/g, " ").toLowerCase();
    if (!_VISION_WORD_RE.test(word)) return null;
    alts.push({
      word,
      not: m[2] ? [`${word}${m[2]}`.replace(/\s+/g, " ").toLowerCase()] : [],
    });
  }
  return alts;
}

// `description is search('…')`, `'parcel' in description`, or several of
// those joined by `or`: the words the description must mention, each with
// what it must not be part of (null for a pattern that is more than a list).
// Null unless every alternative is one of those.
function _visionMentions(part) {
  const alts = _splitTopLevel(_unwrapParens(part), "or");
  if (!alts) return null;
  const found = [];
  let listed = true;
  for (const alt of alts) {
    const a = _unwrapParens(alt);
    const inMatch = a.match(_VISION_IN_RE);
    if (inMatch) {
      found.push({ word: inMatch[1].toLowerCase(), not: [] });
      continue;
    }
    const search = _VISION_SEARCH_RES.map((re) => a.match(re)).find(Boolean);
    if (!search) return null;
    const words = _patternWords(search[2]);
    if (!words) listed = false;
    else found.push(...words);
  }
  if (!listed) return { visionMentions: null };
  // A word listed twice is excluded only where every listing excludes it:
  // `box(?! truck)|box` matches "box truck".
  const merged = new Map();
  for (const { word, not } of found) {
    const prev = merged.get(word);
    merged.set(word, prev ? prev.filter((x) => not.includes(x)) : not);
  }
  // "packages" next to an unrestricted "package" says nothing more.
  const plural = (w) =>
    [...merged].some(
      ([u, not]) => !not.length && (w === `${u}s` || w === `${u}es`),
    );
  return {
    visionMentions: [...merged]
      .filter(([w, not]) => not.length || !plural(w))
      .map(([word, not]) => ({ word, not })),
  };
}

const _QUOTED_RE = /['"]([^'"]*)['"]/g;
const _CLAUSE_SHAPES = [
  // `trigger.from_state is not none` only guards the clause after it against
  // an entity that has just appeared; it says nothing about the home.
  [/^trigger\.(?:from|to)_state\s+is\s+not\s+none$/, () => ({ guard: true })],
  [
    /^trigger\.entity_id\s*==\s*['"]([^'"]+)['"]$/,
    (m) => ({ triggeredBy: [m[1]] }),
  ],
  [
    /^trigger\.entity_id\s+in\s+[[(]((?:\s*['"][^'"]+['"]\s*,?)+)[\])]$/,
    (m) => ({ triggeredBy: [...m[1].matchAll(_QUOTED_RE)].map((q) => q[1]) }),
  ],
  [
    /^trigger\.(from|to)_state\.state\s*(==|!=)\s*['"]([^'"]*)['"]$/,
    (m) => ({ triggerState: m[1], negated: m[2] === "!=", state: m[3] }),
  ],
  [
    /^(not\s+)?is_state\(\s*['"]([^'"]+)['"]\s*,\s*['"]([^'"]+)['"]\s*\)$/,
    (m) => ({ entity: m[2], negated: !!m[1], state: m[3] }),
  ],
  [
    /^states\(\s*['"]([^'"]+)['"]\s*\)\s*(==|!=)\s*['"]([^'"]*)['"]$/,
    (m) => ({ entity: m[1], negated: m[2] === "!=", state: m[3] }),
  ],
  // An MQTT payload that is not JSON leaves `payload_json` undefined. Next to
  // a check that reads the payload, which fails without it anyway, it only
  // keeps that check from erroring; anywhere else it filters messages. A
  // field's own `is defined` filters messages, so it is never one.
  [/^trigger\.payload_json\s+is\s+defined$/, () => ({ payloadGuard: true })],
  [
    /^trigger\.payload_json\.type\s*==\s*['"]description['"]$/,
    () => ({ visionDescribed: true }),
  ],
  [
    /^trigger\.payload_json\.camera\s*==\s*['"]([^'"]+)['"]$/,
    (m) => ({ visionCamera: [m[1]] }),
  ],
  [
    /^trigger\.payload_json\.camera\s+in\s+[[(]((?:\s*['"][^'"]+['"]\s*,?)+)[\])]$/,
    (m) => ({ visionCamera: [...m[1].matchAll(_QUOTED_RE)].map((q) => q[1]) }),
  ],
];

// The checks of a template that is a conjunction of shapes the chart can
// phrase — the trigger that fired, the state it left or reached, an entity's
// state, a numeric comparison, what Selora Vision saw. Null when any clause
// is something else, so a template is either described in full or not at all.
function _templateClauses(template) {
  const inner = _templateInner(template);
  if (!inner) return null;
  // A top-level `or` is a conjunction of one: the words a description may
  // mention.
  const parts =
    _splitTopLevelAnd(inner) ?? (_visionMentions(inner) ? [inner] : null);
  if (!parts) return null;
  const clauses = [];
  let payloadGuard = false;
  for (const part of parts) {
    const shape = _CLAUSE_SHAPES.find(([re]) => re.test(part));
    if (shape) {
      const clause = shape[1](part.match(shape[0]));
      if (clause.payloadGuard) payloadGuard = true;
      else if (!clause.guard) clauses.push(clause);
    } else if (
      _describeComparisonTemplate(null, `{{ ${part} }}`, () => "x") != null
    ) {
      clauses.push({ comparison: part });
    } else {
      const mentions = _visionMentions(part);
      if (!mentions) return null;
      clauses.push(mentions);
    }
  }
  const readsPayload = clauses.some(
    (c) => c.visionDescribed || c.visionCamera || "visionMentions" in c,
  );
  if (payloadGuard && !readsPayload) return null;
  return clauses.length ? clauses : null;
}

// "package, parcel or box"; past five words, "package, …, courier or 6 more".
function _wordList(words, t) {
  const shown = words.length > 5 ? words.slice(0, 5) : words.slice(0, -1);
  const last =
    words.length > 5 ? t("vision_more", words.length - 5) : words.at(-1);
  return shown.length ? `${shown.join(", ")}${t("or")}${last}` : last;
}

// A Frigate camera is named like its entity in the Frigate integration.
function _visionCameraName(hass, camera) {
  const eid = `camera.${camera}`;
  return hass?.states?.[eid] ? fmtEntity(hass, eid) : humanizeToken(camera);
}

function _describeTemplateClause(hass, clause, t, lang) {
  if (clause.comparison)
    return _describeComparisonTemplate(
      hass,
      `{{ ${clause.comparison} }}`,
      t,
      lang,
    );
  if (clause.triggeredBy)
    return t(
      "cond_triggered_by",
      clause.triggeredBy.map((e) => fmtEntity(hass, e)).join(t("or")),
    );
  if (clause.visionDescribed) return t("cond_vision_described");
  if (clause.visionCamera)
    return t(
      "cond_vision_camera",
      clause.visionCamera.map((c) => _visionCameraName(hass, c)).join(t("or")),
    );
  if ("visionMentions" in clause) {
    if (!clause.visionMentions) return t("cond_vision_pattern");
    const words = clause.visionMentions.map(({ word, not }) =>
      not.length ? t("vision_word_except", word, not.join(t("or"))) : word,
    );
    return t("cond_vision_mentions", _wordList(words, t));
  }
  const st = fmtState(clause.state, lang);
  if (clause.triggerState === "from")
    return t(clause.negated ? "cond_prev_is_not" : "cond_prev_is", st);
  if (clause.triggerState === "to")
    return t(clause.negated ? "cond_new_is_not" : "cond_new_is", st);
  return t(
    clause.negated ? "cond_is_not" : "cond_is",
    fmtEntity(hass, clause.entity),
    st,
  );
}

/**
 * A template condition made of several checks joined by `and`, rewritten as
 * an `and` group of one template condition per check, so the chart draws each
 * as its own step instead of one opaque "Template evaluates to true". Null
 * when the template is a single check or has a part the chart cannot phrase.
 *
 * @param {Object} cond - an object-form condition
 * @returns {Object|null} the equivalent `and` condition
 */
export function splitTemplateCondition(cond) {
  if (cond?.condition !== "template") return null;
  if (_describeComparisonTemplate(null, cond.value_template, () => "x"))
    return null;
  const parts = _splitTopLevelAnd(_templateInner(cond.value_template));
  const clauses = _templateClauses(cond.value_template);
  if (!parts || !clauses || clauses.length < 2) return null;
  const { value_template: _drop, ...rest } = cond;
  return {
    ...rest,
    condition: "and",
    conditions: parts
      .filter((p) => _templateClauses(`{{ ${p} }}`) != null)
      .map((p) => ({ condition: "template", value_template: `{{ ${p} }}` })),
  };
}

/**
 * Expand HA's shorthand condition syntax — a bare template string, accepted
 * anywhere a condition is (`if:`, `conditions:`, nested and/or/not lists) —
 * into the equivalent `template` condition. Every consumer then sees one
 * shape: `describeFlowItem` returns any non-object verbatim, so an
 * un-normalized shorthand renders as raw Jinja, and `collectFlowEntityIds`
 * skips non-objects, so its entities get no links either. Anything already
 * in object form passes through untouched.
 *
 * @param {Object|string} cond - condition, possibly in shorthand form
 * @returns {Object|string} object-form condition (non-string input unchanged)
 */
export function normalizeCondition(cond) {
  return typeof cond === "string"
    ? { condition: "template", value_template: cond }
    : cond;
}

/**
 * Describe a single HA flow item (trigger, condition, or action) as a human-readable string.
 *
 * Dispatches on three sections:
 *   1. Triggers — keyed on `item.platform` or `item.trigger` (e.g. "time", "state", "sun")
 *   2. Conditions — keyed on `item.condition` (e.g. "state", "time", "sun")
 *   3. Actions — keyed on `item.service` or `item.action`, then structural keys (delay, choose, etc.)
 *
 * Falls back to a readable summary of the item's keys if none of the above match.
 *
 * @param {{ states?: Object, language?: string }} hass - Home Assistant instance for entity name lookups and locale
 * @param {Object} item - trigger, condition, or action object from an automation
 * @param {{ triggers?: Object[] }} [ctx] - surrounding automation context; `triggers`
 *   lets `condition: trigger` resolve its trigger id to the trigger it references
 * @returns {string} human-readable description
 */
// Signed seconds as `{label, neg}` — the sign is the DIRECTION and the label is
// always the magnitude, because the phrasing key states the direction in words.
function _secondsOffset(total) {
  const abs = Math.abs(total);
  const h = Math.floor(abs / 3600);
  const m = Math.floor((abs % 3600) / 60);
  const sec = Math.round(abs % 60);
  const parts = [];
  if (h) parts.push(`${h}h`);
  if (m) parts.push(`${m}min`);
  if (sec) parts.push(`${sec}s`);
  return { label: parts.join(" ") || `${abs}s`, neg: total < 0 };
}

// A sun offset as `{label, neg}`, from any of the shapes HA's
// `positive_time_period` accepts: a signed "HH:MM:SS" string, signed seconds,
// or a `{hours, minutes}` mapping. Extracted from the sun TRIGGER, which had
// this inline, so the sun CONDITION renders its window the same way — a
// condition keeps its offset in `after_offset` / `before_offset`, and with
// those ignored the chip read "after sunset" for a window the user asked to
// start fifteen minutes earlier. Returns null when there is no offset, which
// is the case the caller renders as the bare event.
function _sunOffset(offset) {
  if (offset === null || offset === undefined || offset === "") return null;
  // A mapping is reduced to signed seconds first. `cv.time_period` accepts a
  // signed one — `{minutes: -30}` is half an hour BEFORE — and handing that to
  // `fmtDuration` keeps the minus inside the label, so the chip read "after
  // -30m after sunset" instead of "after 30m before sunset": the direction
  // stated twice, once wrongly.
  if (typeof offset === "object") {
    const total =
      (Number(offset.days) || 0) * 86400 +
      (Number(offset.hours) || 0) * 3600 +
      (Number(offset.minutes) || 0) * 60 +
      (Number(offset.seconds) || 0) +
      (Number(offset.milliseconds) || 0) / 1000;
    if (total) return _secondsOffset(total);
    // Not a shape we recognise as a duration — better the raw value than
    // silently no offset at all.
    const label = fmtDuration(offset);
    return label ? { label, neg: false } : null;
  }
  if (typeof offset === "number") {
    if (!offset) return null;
    return _secondsOffset(offset);
  }
  if (typeof offset !== "string") return null;
  const neg = offset.startsWith("-");
  const raw = neg ? offset.slice(1) : offset;
  const [h, m, sec] = raw.split(":").map(Number);
  const parts = [];
  if (h) parts.push(`${h}h`);
  if (m) parts.push(`${m}min`);
  if (sec) parts.push(`${sec}s`);
  const label = parts.join(" ");
  // An all-zero offset is not an offset; anything unparseable falls back to the
  // raw value rather than being dropped, which is the failure this fixes.
  if (!label) return /^[0:]+$/.test(raw) ? null : { label: offset, neg: false };
  return { label, neg };
}

// A wait's `timeout` as " up to 30s", or "" when there is none or it is a
// template. HA takes a mapping, seconds, or "HH:MM[:SS]".
function _waitLimit(timeout, t) {
  if (timeout == null || timeout === "") return "";
  let value = timeout;
  if (typeof timeout === "number") value = { seconds: timeout };
  else if (typeof timeout === "string") {
    const m = timeout.trim().match(/^(\d+):(\d{1,2})(?::(\d{1,2}))?$/);
    if (!m) return "";
    value = { hours: +m[1], minutes: +m[2], seconds: +(m[3] || 0) };
  }
  if (typeof value !== "object") return "";
  const label = fmtDuration(value);
  return label && label !== String(value) ? t("wait_limit", label) : "";
}

export function describeFlowItem(hass, item, ctx) {
  if (!item || typeof item !== "object") return String(item ?? "");
  const T = _phrases(hass);
  const t = (k, ...a) => _val(T, k, ...a);
  const lang = hass?.language;

  const p = item.platform || item.trigger;

  // ── Triggers ──────────────────────────────────────────────────────────────
  if (p === "time") {
    const raw = item.at;
    if (Array.isArray(raw)) {
      return t(
        "when_time_is_any",
        raw.map((x) => fmtTime(hass, x)).join(t("or")),
      );
    }
    return t("when_time_is", fmtTime(hass, raw));
  }
  if (p === "sun") {
    const ev =
      item.event === "sunset"
        ? t("sunset")
        : item.event === "sunrise"
          ? t("sunrise")
          : humanizeToken(item.event || "sun event").toLowerCase();
    const off = _sunOffset(item.offset);
    if (off) return t("sun_offset", off.label, off.neg, ev);
    return t("when_it_is", ev);
  }
  if (p === "state") {
    const eid = _withAttribute(
      _entityNamesOr(hass, item.entity_id, t),
      item.attribute,
    );
    const rawTo = Array.isArray(item.to)
      ? null // a list can't match the on/off shortcuts below
      : item.to == null
        ? null
        : String(item.to);
    // A list of source states is NOT the same as no source constraint. Collapsing
    // an array to null made `from: ["off", "unavailable"], to: "on"` render as a
    // bare "turns on", hiding the restriction. `null` here means absent; anything
    // present becomes a list so a single-element `["off"]` and a scalar `"off"`
    // compare identically below.
    const fromList = item.from == null ? null : asArray(item.from).map(String);
    // HA allows ONE source constraint (`from` xor `not_from`) alongside ONE
    // destination constraint (`to` xor `not_to`). Describing a single side left a
    // constrained trigger reading broader than it actually is — `from: home` with
    // `not_to: unavailable` claimed it fires on leaving ANY state.
    const fromState = _statesOr(item.from, lang, t);
    const toState = _statesOr(item.to, lang, t);
    const notFrom = _statesOr(item.not_from, lang, t);
    const notTo = _statesOr(item.not_to, lang, t);
    const duration = fmtDuration(item.for);
    const dur = duration ? t("for_duration", duration) : "";

    // "turns on" already implies coming from off, so that phrasing stays correct
    // when the source is either unconstrained or exactly the implied complement.
    // Any other source constraint has to be spelled out. Branch on the raw state
    // token (locale-independent); localized labels are only for output.
    // Implied only when the source is absent, or is exactly the one complementary
    // state. A multi-state list always says something the shortcut would drop.
    const sourceIsOnly = (state) =>
      fromList === null || (fromList.length === 1 && fromList[0] === state);
    const sourceImplied =
      !notFrom &&
      ((rawTo === "on" && sourceIsOnly("off")) ||
        (rawTo === "off" && sourceIsOnly("on")));
    if (sourceImplied && rawTo === "on") return t("when_turns_on", eid, dur);
    if (sourceImplied && rawTo === "off") return t("when_turns_off", eid, dur);

    // Both sides present — one phrase per source×destination combination.
    if (fromState && toState)
      return t("when_changes_from_to", eid, fromState, toState, dur);
    if (fromState && notTo)
      return t("when_changes_from_to_other", eid, fromState, notTo, dur);
    if (notFrom && toState)
      return t("when_changes_from_other_to", eid, notFrom, toState, dur);
    if (notFrom && notTo)
      return t("when_changes_from_other_to_other", eid, notFrom, notTo, dur);

    // One side only.
    if (toState) return t("when_becomes", eid, toState, dur);
    if (notTo) return t("when_changes_to_other", eid, notTo, dur);
    if (fromState) return t("when_changes_from", eid, fromState, dur);
    if (notFrom) return t("when_changes_from_other", eid, notFrom, dur);

    // A bare state trigger on a sensor fires on every reported value —
    // "value changes" says that; "changes state" reads like on/off.
    const firstId = String(asArray(item.entity_id)[0] || "");
    if (firstId.startsWith("sensor.") || item.attribute)
      return `${t("when_value_changes", eid)}${dur}`;
    return t("when_changes_state", eid, dur);
  }
  if (p === "numeric_state") {
    const eid = _withAttribute(
      _entityNamesOr(hass, item.entity_id, t),
      item.attribute,
    );
    const above = fmtNumericValue(item.entity_id, item.above);
    const below = fmtNumericValue(item.entity_id, item.below);
    // `for:` is as load-bearing here as on a state trigger — a threshold that
    // must hold for 10 minutes is a different rule from one that fires instantly.
    const nsDuration = fmtDuration(item.for);
    const nsDur = nsDuration ? t("for_duration", nsDuration) : "";
    if (item.above != null && item.below != null)
      return `${t("when_between", eid, above, below)}${nsDur}`;
    if (item.above != null)
      return `${t("when_rises_above", eid, above)}${nsDur}`;
    if (item.below != null)
      return `${t("when_drops_below", eid, below)}${nsDur}`;
    return `${t("when_value_changes", eid)}${nsDur}`;
  }
  if (p === "homeassistant") {
    const ev =
      item.event === "start"
        ? t("ha_starts")
        : item.event === "shutdown"
          ? t("ha_shuts_down")
          : t("ha_changes_state");
    return t("when_ha", ev);
  }
  if (p === "time_pattern") {
    if (item.seconds != null) return t("every_seconds", item.seconds);
    if (item.minutes != null) return t("every_minutes", item.minutes);
    if (item.hours != null) return t("every_hours", item.hours);
    return t("on_time_pattern");
  }
  if (p === "template") {
    const tmpl = item.value_template || "";
    const entityMatch = tmpl.match(/states\(['"]([^'"]+)['"]\)/);
    if (entityMatch)
      return t("when_template_entity", fmtEntity(hass, entityMatch[1]));
    return t("when_template_met");
  }
  if (p === "event") {
    if (item.event_type) {
      // `event_data` is what narrows the event to this rule — a ZHA trigger
      // on one button's `command: on`, not every event the bus carries.
      const filters = Object.entries(
        item.event_data && typeof item.event_data === "object"
          ? item.event_data
          : {},
      )
        .filter(([k]) => !_SECRET_DATA_KEYS.test(k))
        .map(([k, v]) => [k, _literalDataValue(v)])
        .filter(([, v]) => v != null)
        .map(([k, v]) => `${k.replace(/_/g, " ")}: ${v}`);
      const known = _KNOWN_EVENT_KEYS.get(item.event_type);
      const label = known
        ? t(known)
        : t("when_event", humanizeToken(item.event_type).toLowerCase());
      return filters.length ? `${label} (${filters.join(", ")})` : label;
    }
    return t("when_event_generic");
  }
  if (p === "device") {
    const triggerType = item.type
      ? humanizeToken(item.type).toLowerCase()
      : t("triggered");
    const devName = _deviceName(hass, item.device_id);
    if (devName) return t("when_named_device", devName, triggerType);
    return item.device_id
      ? t("when_device_triggered", triggerType)
      : t("when_device_is", triggerType);
  }
  if (p === "zone") {
    const eid = fmtEntities(hass, item.entity_id, lang);
    const zone = fmtEntity(hass, item.zone);
    const rawEvent = String(item.event || "enter");
    const ev =
      rawEvent === "enter"
        ? t("zone_enters")
        : rawEvent === "leave"
          ? t("zone_leaves")
          : humanizeToken(rawEvent).toLowerCase();
    return `${eid} ${ev} ${zone}`.trim();
  }
  if (p === "mqtt") {
    if (_VISION_TOPIC_RE.test(String(item.topic || "")))
      return t("when_vision_update");
    return item.topic ? t("when_mqtt_topic", item.topic) : t("when_mqtt");
  }
  if (p === "webhook") return t("when_webhook");
  if (p === "tag") return t("when_tag", item.tag_id || "");
  if (p === "geo_location") return t("when_geo");
  if (p === "calendar") {
    const eventName = item.event
      ? humanizeToken(item.event).toLowerCase()
      : t("calendar_event");
    const entity = item.entity_id
      ? t("on_entity", fmtEntity(hass, item.entity_id))
      : "";
    return t("when_calendar", eventName, entity);
  }
  if (p) return t("when_trigger_happens");

  // ── Conditions ─────────────────────────────────────────────────────────────
  const cond = item.condition;
  if (cond === "state") {
    const eid = _withAttribute(
      fmtEntities(hass, item.entity_id, lang),
      item.attribute,
    );
    const st = _statesOr(item.state ?? item.to, lang, t);
    // A state condition takes `for:` too ("has been off for 10 minutes");
    // dropping it made a debounced check read as an instantaneous one.
    const condDuration = fmtDuration(item.for);
    const condDur = condDuration ? t("for_duration", condDuration) : "";
    return `${t("cond_is", eid, st)}${condDur}`;
  }
  if (cond === "numeric_state") {
    const eid = _withAttribute(
      fmtEntities(hass, item.entity_id, lang),
      item.attribute,
    );
    if (item.above != null && item.below != null)
      return t("cond_between", eid, item.above, item.below);
    if (item.above != null) return t("cond_above", eid, item.above);
    if (item.below != null) return t("cond_below", eid, item.below);
    return t("cond_numeric", eid);
  }
  if (cond === "time") {
    const parts = [];
    if (item.after) parts.push(t("cond_after_time", fmtTime(hass, item.after)));
    if (item.before)
      parts.push(t("cond_before_time", fmtTime(hass, item.before)));
    if (item.weekday)
      parts.push(t("cond_on_weekday", fmtWeekdays(item.weekday, lang)));
    return parts.length ? parts.join(t("joiner_dot")) : t("cond_time_window");
  }
  if (cond === "template") {
    const parsed = _describeComparisonTemplate(
      hass,
      item.value_template,
      t,
      lang,
    );
    if (parsed) return parsed;
    const clauses = _templateClauses(item.value_template);
    if (clauses)
      return clauses
        .map((c) => _describeTemplateClause(hass, c, t, lang))
        .join(t("and"));
    // Unphrasable, but naming what it reads still tells more than nothing.
    const ids = collectFlowEntityIds(item);
    return ids.length
      ? t("cond_template_on", fmtEntities(hass, ids, lang))
      : t("cond_template_true");
  }
  if (cond === "trigger") {
    // Ties a choose-branch to the trigger that fired. Time triggers get
    // condition-style phrasing ("at 11:00") so the node reads like its
    // sibling conditions; other trigger types have no natural condition
    // form and quote the trigger card's own description instead.
    const ids = asArray(item.id).map(String);
    const matched = asArray(ctx?.triggers).filter((tr, i) =>
      ids.includes(_triggerEffectiveId(tr, i)),
    );
    if (
      matched.length &&
      matched.every((tr) => (tr.platform || tr.trigger) === "time")
    ) {
      const times = matched
        .flatMap((tr) => asArray(tr.at))
        .map((x) => fmtTime(hass, x));
      if (times.length) return t("cond_at_time", times.join(t("or")));
    }
    const labels = matched.map((tr) => describeFlowItem(hass, tr, ctx));
    const label = (labels.length ? labels : ids).join(t("or"));
    return t("cond_triggered_by", label);
  }
  if (cond === "sun") {
    // `t("sunset")` rather than the raw value: the condition branch used to
    // print the key verbatim, so the one chip in this whole describer that is
    // always a fixed HA token was the one left untranslated.
    const sunEvent = (value) =>
      value === "sunset"
        ? t("sunset")
        : value === "sunrise"
          ? t("sunrise")
          : humanizeToken(String(value)).toLowerCase();
    // `after: sunset` + `after_offset: -00:15:00` is "after 15min before
    // sunset" — the bound and the shift are separate facts and the chip needs
    // both, or a window asked to open early reads as opening at sunset.
    const bound = (value, offset) => {
      const off = _sunOffset(offset);
      return off
        ? t("sun_offset", off.label, off.neg, sunEvent(value))
        : sunEvent(value);
    };
    // BOTH bounds on one condition is HA's wrap-around window (see
    // `components/sun/condition.py`: the sunset/sunrise pair evaluates as an
    // OR, not an AND), so it is one fact and reads as one — ", " between the
    // halves states them as two independent tests, which is the reading that
    // makes a night window look impossible.
    if (item.after && item.before)
      return t(
        "cond_sun_window",
        bound(item.after, item.after_offset),
        bound(item.before, item.before_offset),
      );
    const parts = [];
    if (item.after)
      parts.push(t("cond_after_sun", bound(item.after, item.after_offset)));
    if (item.before)
      parts.push(t("cond_before_sun", bound(item.before, item.before_offset)));
    return parts.join(", ") || t("cond_sun_position");
  }
  if (cond === "and") return t("cond_all", asArray(item.conditions).length);
  if (cond === "or") return t("cond_any", asArray(item.conditions).length);
  if (cond === "not") return t("cond_none");
  if (cond === "zone") {
    const eid = fmtEntities(hass, item.entity_id, lang);
    return t("cond_in_zone", eid, fmtEntity(hass, item.zone));
  }
  if (cond === "device") {
    const ty = item.type ? String(item.type).replace(/_/g, " ") : null;
    const devName = _deviceName(hass, item.device_id);
    if (devName && ty) return t("cond_named_device", devName, ty);
    return ty || t("cond_device");
  }
  if (cond) return String(cond).replace(/_/g, " ");

  // ── Actions ────────────────────────────────────────────────────────────────
  const svc = item.service || item.action;
  if (svc) {
    const svcStr = String(svc);
    const [domain = "", svcName = svc] = svcStr.split(".");

    if (
      svcStr === "notify.persistent_notification" ||
      domain === "persistent_notification"
    ) {
      return _notifyLabel(hass, t, null, item.data, 60);
    }
    if (domain === "notify") {
      const target = _notifyTargetName(hass, item, svcName, lang);
      return _notifyLabel(hass, t, target, item.data, 50);
    }
    if (domain === "tts") {
      const players = _ttsMediaPlayers(item);
      const where = players.length ? fmtEntities(hass, players, lang) : "";
      const said = _describeTextField(hass, item.data?.message, t);
      if (said?.kind === "text") {
        const short = _truncate(said.text, 50);
        return where
          ? t("say_quoted_on", short, where)
          : t("say_quoted", short);
      }
      if (said?.kind === "ref")
        return where
          ? t("say_with_on", said.label, where)
          : t("say_with", said.label);
      return where ? t("tts_on", where) : t("tts");
    }

    const ACTION_KEYS = {
      turn_on: "action_turn_on",
      turn_off: "action_turn_off",
      toggle: "action_toggle",
      lock: "action_lock",
      unlock: "action_unlock",
      open_cover: "action_open_cover",
      close_cover: "action_close_cover",
      set_temperature: "action_set_temperature",
      set_value: "action_set_value",
      send_command: "action_send_command",
      reload: "action_reload",
      volume_set: "action_volume_set",
    };
    const actionKey = ACTION_KEYS[svcName];
    const name = actionKey
      ? t(actionKey)
      : svcName.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
    const targets = item.target?.entity_id ?? item.data?.entity_id;
    const tgt = fmtEntities(hass, targets, lang);
    const extras = [];
    if (item.data?.brightness_pct != null)
      extras.push(t("extra_brightness", item.data.brightness_pct));
    if (item.data?.temperature != null)
      extras.push(t("extra_temp", item.data.temperature));
    if (item.data?.color_temp != null)
      extras.push(t("extra_color_temp", item.data.color_temp));
    if (item.data?.volume_level != null) {
      const volume = _volumeLabel(item.data.volume_level);
      if (volume) extras.push(t("extra_volume", volume));
    }
    if (item.data?.message && !String(item.data.message).includes("{{")) {
      const short =
        item.data.message.length > 50
          ? item.data.message.slice(0, 47) + "…"
          : item.data.message;
      extras.push(`"${short}"`);
    }
    if (item.data?.title && !String(item.data.title).includes("{{"))
      extras.push(item.data.title);
    const other = _otherDataExtras(item.data, svcName);
    extras.push(...other.labelled);
    const detail = extras.length ? ` (${extras.join(", ")})` : "";
    const sets = other.primary.length ? ` → ${other.primary.join(", ")}` : "";
    return tgt ? `${name} ${tgt}${sets}${detail}` : `${name}${sets}${detail}`;
  }
  if (item.delay) {
    const d = item.delay;
    if (typeof d === "string") return t("wait_str", fmtDuration(d));
    const label = fmtDuration(d);
    return label && label !== String(d)
      ? t("wait_parts", label)
      : t("wait_plain");
  }
  if (item.wait_template) {
    const what = _describeComparisonTemplate(hass, item.wait_template, t, lang);
    if (!what) return t("wait_until");
    return t("wait_until_event", what, _waitLimit(item.timeout, t));
  }
  if (item.wait_for_trigger) {
    // Each trigger reads "When X turns off"; drop the "When" so it follows
    // "until". A trigger phrased another way ("Every 5 minutes") stays whole.
    const prefix = t("when_prefix");
    const whats = asArray(item.wait_for_trigger)
      .filter((tr) => tr && typeof tr === "object")
      .map((tr) => {
        const d = describeFlowItem(hass, tr, ctx);
        return d.startsWith(prefix) ? d.slice(prefix.length) : d;
      });
    if (!whats.length) return t("wait_for_trigger");
    return t(
      "wait_until_event",
      whats.join(t("or")),
      _waitLimit(item.timeout, t),
    );
  }
  if (item.scene) return t("activate_scene", fmtEntity(hass, item.scene));
  if (item.choose) return t("choose_between", asArray(item.choose).length);
  // Callers that expand `if`/`then`/`else` structurally never reach this;
  // it keeps a collapsed conditional readable instead of letting the generic
  // key/value fallback print "if: … · then: …, …".
  if (item.if != null) {
    const thenCount = asArray(item.then).length;
    const elseCount = asArray(item.else).length;
    return elseCount
      ? t("if_then_else", thenCount, elseCount)
      : t("if_then", thenCount);
  }
  if (item.repeat) {
    const r = item.repeat;
    if (r.count != null) return t("repeat_count", r.count);
    if (r.while) return t("repeat_while");
    if (r.until) return t("repeat_until");
    return t("repeat");
  }
  if (item.parallel) return t("parallel", asArray(item.parallel).length);
  if (item.sequence) return t("sequence", asArray(item.sequence).length);
  if (item.variables) {
    const vars =
      typeof item.variables === "object" && !Array.isArray(item.variables)
        ? Object.entries(item.variables)
        : [];
    if (!vars.length) return t("set_variables");
    // An entity value names the entity (and becomes a chip); a short literal
    // shows as-is; a template has no value until it runs, so only its name.
    const parts = vars.map(([name, value]) => {
      if (_isEntityIdValue(value))
        return `${name} = ${fmtEntities(hass, value, lang)}`;
      if (
        (typeof value === "string" &&
          !value.includes("{{") &&
          !value.includes("{%")) ||
        typeof value === "number" ||
        typeof value === "boolean"
      ) {
        const s = String(value);
        return `${name} = ${s.length > 40 ? s.slice(0, 37) + "…" : s}`;
      }
      return name;
    });
    return t("set_variables_list", parts.join(", "));
  }
  if (item.stop) return t("stop_label", item.stop);
  if (item.event) return t("fire_event", String(item.event).replace(/_/g, " "));

  // ── Human-readable fallback ─────────────────────────────────────────────
  const SKIP = new Set(["id", "enabled", "mode", "alias", "description"]);
  const readable = Object.entries(item)
    .filter(([k, v]) => !SKIP.has(k) && v != null && v !== "")
    .map(([k, v]) => {
      const label = k.replace(/_/g, " ");
      const strVal =
        typeof v === "string"
          ? v
          : Array.isArray(v)
            ? v.map((x) => (typeof x === "object" ? "…" : x)).join(", ")
            : String(v);
      if (strVal.includes("{{") || strVal.includes("{%")) return null;
      return `${label}: ${strVal}`;
    })
    .filter(Boolean)
    .slice(0, 3);
  return readable.length
    ? readable.join(t("joiner_dot"))
    : t("automation_step");
}

/**
 * Pull every entity_id referenced by a single trigger / condition / action.
 * Covers the spots HA understands today:
 *   - Triggers / conditions: top-level `entity_id` (state, numeric_state, zone, …).
 *   - Actions: `target.entity_id` plus the deprecated `data.entity_id`.
 *   - "Device" triggers/actions don't carry an entity_id — they reference a
 *     device by id, which can't be opened with the more-info dialog anyway,
 *     so we skip those.
 * Returns a de-duplicated array in source order, preserving the order the
 * automation listed them.
 *
 * @param {Object} item - trigger, condition, or action object
 * @returns {string[]}
 */
export function collectFlowEntityIds(item) {
  if (!item || typeof item !== "object") return [];
  const out = [];
  const seen = new Set();
  const push = (val) => {
    if (val == null) return;
    const arr = Array.isArray(val) ? val : [val];
    for (const v of arr) {
      if (typeof v !== "string" || !v) continue;
      // Heuristic: an entity_id always has exactly one dot between domain
      // and object_id (snake_case both sides). Filters out device_ids,
      // area_ids, templated values (`{{ states(...) }}`), and special
      // sentinels like `all` — clicking those would dispatch
      // `hass-more-info` with an invalid ID and render broken chips.
      if (!_ENTITY_ID_RE.test(v)) continue;
      if (seen.has(v)) continue;
      seen.add(v);
      out.push(v);
    }
  };
  push(item.entity_id);
  push(item.target?.entity_id);
  push(item.data?.entity_id);
  // `tts.speak` names its speaker here, not in `target` (which is the engine).
  push(item.data?.media_player_entity_id);
  // A `variables` step that binds an entity names it in its description.
  if (item.variables && typeof item.variables === "object") {
    for (const v of Object.values(item.variables)) {
      if (_isEntityIdValue(v)) push(v);
    }
  }
  // Template triggers/conditions reference entities inside Jinja calls —
  // surface those too so their descriptions get clickable chips.
  for (const tpl of [item.value_template, item.wait_template]) {
    if (typeof tpl !== "string") continue;
    for (const m of tpl.matchAll(
      /(?:states|state_attr|is_state|is_state_attr)\(\s*['"]([^'"]+)['"]/g,
    )) {
      push(m[1]);
    }
    // `trigger.entity_id in ['sensor.a', 'sensor.b']` reads "Triggered by A or B".
    for (const clause of _templateClauses(tpl) || []) push(clause.triggeredBy);
  }
  // A wait names the entities of the triggers it waits for.
  for (const tr of asArray(item.wait_for_trigger)) {
    push(collectFlowEntityIds(tr));
  }
  return out;
}

const _ENTITY_ID_RE = /^[a-z0-9_]+\.[a-z0-9_]+$/;
const _VAR_REF_RE = /^\s*\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}\s*$/;

function _isEntityIdValue(v) {
  if (typeof v === "string") return _ENTITY_ID_RE.test(v);
  return (
    Array.isArray(v) &&
    v.length > 0 &&
    v.every((x) => typeof x === "string" && _ENTITY_ID_RE.test(x))
  );
}

// Evaluate plain arithmetic ("50 / 100", "(2 + 3) * 4"); null for anything
// else. A tiny parser, not eval: the input is LLM-written YAML.
function _evalArithmetic(src) {
  const tokens = String(src).match(/\d+(?:\.\d+)?|[-+*/()]/g);
  if (!tokens || tokens.join("") !== String(src).replace(/\s+/g, ""))
    return null;
  let i = 0;
  const factor = () => {
    const tok = tokens[i++];
    if (tok === "-") return -factor();
    if (tok === "(") {
      const v = expr();
      return tokens[i++] === ")" ? v : NaN;
    }
    return tok != null && /^\d/.test(tok) ? Number(tok) : NaN;
  };
  const term = () => {
    let v = factor();
    while (tokens[i] === "*" || tokens[i] === "/")
      v = tokens[i++] === "*" ? v * factor() : v / factor();
    return v;
  };
  const expr = () => {
    let v = term();
    while (tokens[i] === "+" || tokens[i] === "-")
      v = tokens[i++] === "+" ? v + term() : v - term();
    return v;
  };
  const value = expr();
  return i === tokens.length && Number.isFinite(value) ? value : null;
}

// A number written as a number, a numeric string, or a template that is
// only arithmetic (`{{ 50 / 100 }}`); null otherwise.
function _literalNumber(v) {
  if (typeof v === "number") return Number.isFinite(v) ? v : null;
  if (typeof v !== "string") return null;
  const m = v.match(/^\s*\{\{([\s\S]*)\}\}\s*$/);
  return _evalArithmetic(m ? m[1] : v);
}

// A variable's value when the flowchart can state it without running the
// automation: entity ids and numbers. Anything else is undefined.
function _knownValue(v) {
  if (_isEntityIdValue(v)) return v;
  const n = _literalNumber(v);
  return n == null ? undefined : n;
}

// `volume_level` (0–1) as "50%", or the variable it reads ("prev_volume") when
// its value is only known at run time; null for any other template.
// Data keys the action phrasing already states, or that name a target.
const _PHRASED_DATA_KEYS = new Set([
  "entity_id",
  "device_id",
  "area_id",
  "floor_id",
  "label_id",
  "brightness_pct",
  "temperature",
  "color_temp",
  "volume_level",
  "message",
  "title",
]);
// Never echoed into the flowchart.
const _SECRET_DATA_KEYS = /(^|_)(code|pin|password|passcode|token|secret)$/;

function _literalDataValue(v) {
  if (typeof v === "number" || typeof v === "boolean") return String(v);
  if (typeof v === "string") {
    if (!v || v.includes("{{") || v.includes("{%")) return null;
    return v.length > 40 ? v.slice(0, 37) + "…" : v;
  }
  if (Array.isArray(v) && v.length && v.length <= 4) {
    const parts = v.map(_literalDataValue);
    return parts.every((p) => p != null) ? parts.join(", ") : null;
  }
  return null;
}

// Every literal data field the phrasing above leaves out. What an action sets
// is what makes it this action — `select_source` without its source, or
// `set_value` without its value, reads as a step that does nothing in
// particular. The field the service is named after (`source` for
// `select_source`, `option` for `select_option`) is what the step sets, shown
// after an arrow; any other is labelled with its key. Templates have no value
// until the automation runs.
function _otherDataExtras(data, svcName) {
  const out = { primary: [], labelled: [] };
  if (!data || typeof data !== "object" || Array.isArray(data)) return out;
  const entries = Object.entries(data).filter(
    ([k]) => !_PHRASED_DATA_KEYS.has(k) && !_SECRET_DATA_KEYS.test(k),
  );
  for (const [key, raw] of entries) {
    const value = _literalDataValue(raw);
    if (value == null) continue;
    const primary =
      String(svcName).endsWith(`_${key}`) ||
      key === "value" ||
      key === "option";
    if (primary) out.primary.push(value);
    else out.labelled.push(`${key.replace(/_/g, " ")}: ${value}`);
  }
  return out;
}

// A trigger or condition on an attribute watches that attribute, not the
// state: "Thermostat current temperature rises above 22", not "Thermostat
// rises above 22".
function _withAttribute(subject, attribute) {
  if (!attribute || typeof attribute !== "string") return subject;
  return `${subject} ${humanizeToken(attribute).toLowerCase()}`;
}

function _volumeLabel(v) {
  const n = _literalNumber(v);
  if (n != null) return `${Math.round(n * 100)}%`;
  const m = typeof v === "string" ? v.match(_VAR_REF_RE) : null;
  return m ? m[1] : null;
}

// `env` plus the known values of a `variables` mapping; a name rebound to
// something unknown leaves the scope rather than keeping its old value.
function _bindVariables(env, vars) {
  if (!vars || typeof vars !== "object" || Array.isArray(vars)) return env;
  const out = { ...env };
  for (const [name, raw] of Object.entries(vars)) {
    const value = _knownValue(raw);
    if (value === undefined) delete out[name];
    else out[name] = value;
  }
  return out;
}

function _withoutNames(env, names) {
  if (!names.size) return env;
  const out = { ...env };
  for (const name of names) delete out[name];
  return out;
}

// The step lists nested in a block action, each a branch that may not run.
function _nestedSequences(step) {
  return [
    step.then,
    step.else,
    step.default,
    step.sequence,
    step.repeat?.sequence,
    ...asArray(step.choose).map((option) => option?.sequence),
    ...asArray(step.parallel),
  ];
}

// Every name a live `variables` step assigns anywhere in `steps`.
function _assignedNames(steps, out = new Set()) {
  for (const step of asArray(steps)) {
    if (!step || typeof step !== "object") continue;
    if (
      step.enabled !== false &&
      step.variables &&
      typeof step.variables === "object" &&
      !Array.isArray(step.variables)
    ) {
      for (const name of Object.keys(step.variables)) out.add(name);
    }
    for (const nested of _nestedSequences(step)) _assignedNames(nested, out);
  }
  return out;
}

/**
 * Work out, for each trigger, condition and action, which of the
 * automation's variables have a value known without running it — entity ids
 * (`sonos: media_player.living_room`) and numbers
 * (`siren_volume: "{{ 50 / 100 }}"`). A step sees only what was bound before
 * it on its own path: a name a branch or loop assigns is unknown after that
 * block (the branch may not have run), and inside a loop that reassigns it
 * (each pass differs). Naming the wrong entity is worse than showing the
 * template.
 *
 * @param {Object} auto - automation config
 * @returns {(item: Object) => Object<string, string | string[] | number>}
 *   the variables in scope at `item`; the automation's own for anything the
 *   walk did not reach
 */
export function flowVariableScopes(auto) {
  const scopes = new WeakMap();
  const mark = (obj, env) => {
    if (obj && typeof obj === "object") scopes.set(obj, env);
  };
  const markConditions = (conds, env) => {
    for (const c of asArray(conds)) {
      mark(c, env);
      if (c && typeof c === "object") markConditions(c.conditions, env);
    }
  };
  const walk = (steps, env) => {
    for (const step of asArray(steps)) {
      if (!step || typeof step !== "object") continue;
      mark(step, env);
      for (const tr of asArray(step.wait_for_trigger)) mark(tr, env);
      if (step.variables != null) {
        if (step.enabled !== false) env = _bindVariables(env, step.variables);
        continue;
      }
      markConditions(step.if, env);
      walk(step.then, env);
      walk(step.else, env);
      for (const option of asArray(step.choose)) {
        markConditions(option?.conditions, env);
        walk(option?.sequence, env);
      }
      walk(step.default, env);
      walk(step.sequence, env);
      for (const branch of asArray(step.parallel)) walk(branch, env);
      if (step.repeat) {
        const inLoop = _withoutNames(env, _assignedNames(step.repeat.sequence));
        markConditions(step.repeat.while, inLoop);
        markConditions(step.repeat.until, inLoop);
        walk(step.repeat.sequence, inLoop);
      }
      env = _withoutNames(env, _assignedNames(_nestedSequences(step)));
    }
  };
  if (!auto || typeof auto !== "object") return () => ({});
  const base = _bindVariables({}, auto.variables);
  // Triggers run before the automation's variables exist.
  const triggerEnv = _bindVariables({}, auto.trigger_variables);
  for (const tr of asArray(auto.triggers ?? auto.trigger)) mark(tr, triggerEnv);
  markConditions(auto.conditions ?? auto.condition, base);
  walk(auto.actions ?? auto.action, base);
  return (item) => scopes.get(item) ?? base;
}

/**
 * Replace `{{ name }}` references in a flow item with the values the
 * automation's variables bind them to: entity ids where an entity goes, so a
 * templated target reads (and links) as the entity it is, and numbers where a
 * number goes (`volume_level`). Returns the item untouched when nothing
 * resolves.
 *
 * @param {Object} item - trigger, condition, or action object
 * @param {Object<string, string | string[] | number>} [vars] - in scope at `item`, from flowVariableScopes
 * @returns {Object}
 */
export function resolveFlowVariables(item, vars) {
  if (!item || typeof item !== "object" || !vars) return item;
  const lookup = (val, accept) => {
    const m = typeof val === "string" ? val.match(_VAR_REF_RE) : null;
    const v = m ? vars[m[1]] : undefined;
    return v !== undefined && accept(v) ? v : val;
  };
  const entity = (val) => {
    if (!Array.isArray(val)) return lookup(val, _isEntityIdValue);
    const resolved = val.flatMap((v) => lookup(v, _isEntityIdValue));
    return resolved.length !== val.length ||
      resolved.some((v, i) => v !== val[i])
      ? resolved
      : val;
  };
  const number = (val) => lookup(val, (v) => typeof v === "number");
  const swap = (obj, key, resolve) => {
    if (!obj || typeof obj !== "object" || obj[key] == null) return obj;
    const next = resolve(obj[key]);
    return next === obj[key] ? obj : { ...obj, [key]: next };
  };
  let out = swap(item, "entity_id", entity);
  const target = swap(out.target, "entity_id", entity);
  if (target !== out.target) out = { ...out, target };
  let data = swap(out.data, "entity_id", entity);
  data = swap(data, "media_player_entity_id", entity);
  data = swap(data, "volume_level", number);
  if (data !== out.data) out = { ...out, data };
  return out;
}

/**
 * Resolve the device referenced by a device trigger / condition — or the
 * phone a `notify.mobile_app_*` action reaches — so the renderer can turn
 * its name into a link to the device page. Device items
 * carry a `device_id` (not an entity_id), so `collectFlowEntityIds` skips
 * them — this is the device-shaped counterpart. Returns a single-element
 * array (or empty when the item isn't a device item or the registry can't
 * resolve the name) to mirror `collectFlowEntityIds`' shape.
 *
 * @param {{ devices?: Object }} hass
 * @param {Object} item - trigger, condition, or notify action
 * @returns {{ deviceId: string, name: string, domain: string | null }[]}
 */
export function collectFlowDeviceRefs(hass, item) {
  if (!item || typeof item !== "object") return [];
  const svc = String(item.action || item.service || "");
  if (svc.startsWith("notify.")) {
    const phone = _mobileAppDevice(hass, svc.slice("notify.".length));
    return phone ? [{ ...phone, domain: "mobile_app" }] : [];
  }
  const kind = item.platform || item.trigger || item.condition;
  if (kind !== "device" || !item.device_id) return [];
  const name = _deviceName(hass, item.device_id);
  if (!name) return [];
  return [
    { deviceId: String(item.device_id), name, domain: item.domain ?? null },
  ];
}

// True for a state trigger that fires on any change of its entities — no
// target/excluded state, no dwell time, no attribute filter. These exist to
// re-evaluate the automation's conditions, not to express logic of their
// own. `not_from` / `not_to` constrain which transitions fire, so a trigger
// carrying them is NOT bare: hiding or merging it would claim the action can
// run on a transition the trigger explicitly excludes.
function _isBareStateTrigger(tr) {
  if (!tr || typeof tr !== "object") return false;
  const p = tr.platform || tr.trigger;
  return (
    p === "state" &&
    tr.to == null &&
    tr.from == null &&
    tr.not_to == null &&
    tr.not_from == null &&
    !tr.for &&
    !tr.attribute
  );
}

// True if this action runs whenever the automation is triggered, regardless
// of any choose/if branch conditions — a plain service call, a `choose` with
// a `default`, an `if` with an `else`, or a wrapper (parallel/sequence/
// repeat) that contains such an action. A `choose` without a default and an
// `if` without an else are fully conditional (nothing runs unless a branch
// matches). An inline `condition` action is a guard, not an action.
function _actionRunsUnconditionally(a) {
  if (!a || typeof a !== "object") return true;
  // Disabled actions never run, so one cannot be the unconditional path that
  // makes every trigger load-bearing.
  if (a.enabled === false) return false;
  if (Array.isArray(a.choose)) return asArray(a.default).length > 0;
  if (a.if != null) return asArray(a.else).length > 0;
  if (Array.isArray(a.parallel))
    return a.parallel.some(_actionRunsUnconditionally);
  if (Array.isArray(a.sequence))
    return a.sequence.some(_actionRunsUnconditionally);
  if (a.repeat)
    return asArray(a.repeat.sequence ?? a.repeat.actions).some(
      _actionRunsUnconditionally,
    );
  if (a.condition != null) return false;
  return true;
}

// True if any action runs unconditionally on every trigger firing. When so,
// the trigger's timing is load-bearing (e.g. a `choose` default branch runs
// on each change) and must stay visible even if its entity also appears in
// a condition. Errs toward `true` (keep the trigger) in ambiguous cases.
function _hasUnconditionalActionPath(actions) {
  return asArray(actions).some(_actionRunsUnconditionally);
}

/**
 * Collapse consecutive-or-not bare state triggers into one multi-entity
 * trigger, so the flow chart shows a single "When A or B value changes"
 * pill instead of one per sensor. Triggers with an `id` stay separate —
 * a `condition: trigger` may reference them individually.
 *
 * @param {Object[]} triggers
 * @returns {Object[]}
 */
export function mergeEquivalentTriggers(triggers) {
  const out = [];
  let merged = null;
  for (const tr of asArray(triggers)) {
    // A disabled trigger cannot fire. Folding it into a shared pill would claim
    // the automation runs on an entity it ignores, so keep it out of the merge.
    if (!_isBareStateTrigger(tr) || tr.id != null || tr?.enabled === false) {
      out.push(tr);
      continue;
    }
    if (!merged) {
      merged = { ...tr, entity_id: [...asArray(tr.entity_id)] };
      out.push(merged);
    } else {
      merged.entity_id.push(...asArray(tr.entity_id));
    }
  }
  return out;
}

/**
 * Decide which triggers the flow chart should display. A trigger earns a
 * spot only when it says something the logic below doesn't already show.
 * Two kinds are redundant by construction:
 *   - a trigger whose `id` a `condition: trigger` references — that branch
 *     already renders it as "Triggered by …";
 *   - a bare state trigger whose entities all reappear in conditions — it
 *     only re-evaluates the checks shown below.
 * When EVERY trigger is redundant the section is dropped (empty array);
 * otherwise all triggers stay — a partial list would read as the complete
 * set — merged via mergeEquivalentTriggers.
 *
 * @param {Object[]|Object} triggers
 * @param {Object[]|Object} conditions - the automation's top-level conditions
 * @param {Object[]|Object} actions - the automation's actions (walked for choose branches)
 * @returns {Object[]} triggers to render; empty means hide the section
 */
export function displayTriggers(triggers, conditions, actions) {
  const trigs = asArray(triggers);
  if (!trigs.length) return [];
  const refIds = new Set();
  const condEntities = new Set();
  // `negated` tracks whether we're inside a `not` group. A `condition: trigger`
  // under a `not` renders as "NOT triggered by X" — that does NOT tell the user
  // the automation runs on X, so it must not suppress the trigger. Ignoring
  // polarity here hid the trigger entirely and the chart never stated when the
  // automation fires.
  const visitCondition = (raw, negated = false) => {
    // Match what the renderer shows: it normalizes shorthand template
    // strings, so their entities count toward suppression too.
    const c = normalizeCondition(raw);
    if (!c || typeof c !== "object") return;
    // A disabled condition never runs, so it can neither "already show" a
    // trigger via `condition: trigger` nor make a trigger redundant by
    // re-checking its entity. Counting it hid triggers that really do fire.
    if (c.enabled === false) return;
    if (c.condition === "trigger" && !negated)
      for (const id of asArray(c.id)) refIds.add(String(id));
    // A template condition's entities are shown only when it gets a concrete
    // description; an opaque template renders as "Template evaluates to true"
    // with no entity visible, so it must not suppress a matching trigger.
    if (
      c.condition !== "template" ||
      _templateHasConcreteDescription(c.value_template)
    ) {
      for (const eid of collectFlowEntityIds(c)) condEntities.add(eid);
    }
    for (const sub of asArray(c.conditions))
      visitCondition(sub, negated || c.condition === "not");
  };
  const visitAction = (a) => {
    if (!a || typeof a !== "object") return;
    // Same for a disabled action block: its conditions are not evaluated, so
    // they must not suppress a trigger.
    if (a.enabled === false) return;
    // Only walk into constructs renderActionItem actually expands — a
    // construct rendered as one opaque node hides its conditions, so counting
    // them toward trigger suppression would drop a trigger whose overlap the
    // user can't see.
    for (const branch of asArray(a.choose)) {
      for (const c of asArray(branch?.conditions)) visitCondition(c);
      for (const s of asArray(branch?.sequence)) visitAction(s);
    }
    for (const c of asArray(a.if)) visitCondition(c);
    for (const key of ["then", "else", "default", "sequence", "parallel"]) {
      for (const s of asArray(a[key])) visitAction(s);
    }
    for (const s of asArray(a.repeat?.sequence)) visitAction(s);
  };
  // Arrow-wrapped: forEach passes (element, index), and the index would land in
  // visitCondition's `negated` parameter — making every condition after the
  // first look negated.
  asArray(conditions).forEach((c) => visitCondition(c));
  asArray(actions).forEach(visitAction);
  // If any action runs unconditionally, every trigger drives it on each
  // firing, so the trigger section's timing is load-bearing and no trigger
  // is redundant — not even one quoted by a `condition: trigger`, since that
  // reference sits inside a conditional branch and says nothing about when
  // the unconditional sibling action runs.
  const hasUnconditional = _hasUnconditionalActionPath(actions);
  const isRedundant = (tr, i) => {
    if (!tr || typeof tr !== "object") return false;
    // A disabled trigger cannot fire, so "redundant" doesn't apply — and it must
    // not count toward the all-redundant check that hides the whole section.
    // It still renders (marked disabled) so the YAML and the chart agree.
    if (tr.enabled === false) return false;
    if (hasUnconditional) return false;
    // Quoted by a `condition: trigger` — that branch already shows it.
    if (refIds.has(_triggerEffectiveId(tr, i))) return true;
    // Otherwise only a bare state trigger whose entities all recur in
    // (rendered) conditions is pure re-evaluation and safe to hide.
    if (!_isBareStateTrigger(tr)) return false;
    const ids = asArray(tr.entity_id).filter((e) => typeof e === "string");
    return ids.length > 0 && ids.every((e) => condEntities.has(e));
  };
  if (trigs.every(isRedundant)) return [];
  return mergeEquivalentTriggers(trigs);
}
