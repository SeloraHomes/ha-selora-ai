# Event-loop stalls

`loop_watchdog.py` notices when something freezes Home Assistant and names the
integration responsible; the `loop_stalls` check (`insights_checks.py`) turns
that into a Health card. Every integration shares Core's one event loop, so one
blocking call stops the web server, the app, voice and remote access until it
returns, and from outside (the OS monitor, a tunnel health check) it looks like
Core went down with no log line. A HACS integration polling every 10 minutes
with a blocking call froze a hub for ~10 s each time, and remote access dropped
for an hour after one of them.

## Rules

- **The watchdog must never be a load itself.** The only work it puts on the
  loop is one `loop.call_later` beat every 0.5 s, comparing two floats. No HA
  helper, no `async_track_time_interval`, no task per beat.
- **One beat pending, always.** Only the beat re-arms the next, due one beat
  from when it ran, not from the slot it missed: a freeze delays the beat,
  never stacks beats or brings catch-up ones. `start()` is a no-op while
  running and after stop; one watchdog per Home Assistant (`_loop_watchdog`
  in `hass.data`), since two would each see the other's freezes.
- **No thread on a healthy loop.** The sampler starts on a stall and stops
  `SAMPLING_WINDOW_SECONDS` after the last one, so the first freeze is
  measured but not named; the next ones are.
- **The sampler never schedules anything on the loop.** No
  `call_soon_threadsafe`: a frozen loop would queue every call and run them in
  a burst on recovery. It appends to a bounded deque that the next beat drains.
- **Attribution walks the loop thread's stack from the innermost frame
  outwards**, and the first frame inside `custom_components/<d>/` or
  `homeassistant/components/<d>/` names `<d>`: the code that made the blocking
  call, whoever called it.
- **Name an integration only when every sample agrees, and there are at least
  two.** A heartbeat can also be late because the loop worked through a
  backlog of short callbacks; the samples then catch whoever was running at
  each moment, and a card telling the owner to disable an integration must
  not rest on that. Freezes too short to sample twice, with no samples (the
  GIL held in C, the VM paused, before sampling started) or with samples that
  disagree are recorded, but blame nobody.
- **Stalls are not written on their own.** `add_loop_stalls` updates memory;
  the next scan's save carries them, so a hub freezing often doesn't also
  write its store each time. Capped at the newest 200. Entries are not
  unloaded at shutdown, so unload and `EVENT_HOMEASSISTANT_STOP` write the
  store when it holds stalls not yet on disk (`async_save_stalls`).
- **A duration is known to ±0.25 s, and the check allows for it.** A freeze
  can begin anywhere between two beats, so a beat late by `late` means
  `late` to `late + 0.5` s; the midpoint is recorded, and thresholds compare
  with `STALL_UNCERTAINTY` of slack. Recording the lower bound turned a 10 s
  freeze into 9.7 s, a warning instead of critical.
- **Watching starts `START_DELAY_SECONDS` after Home Assistant has started**,
  through timers, because setup legitimately blocks the loop.

## Our own recorder reads

- **Read the rows in the same executor job as the query.** Moving only the
  query off the loop is not enough: `get_significant_states` returns lazy rows,
  and a week of a large home is millions of them. The collector converting them
  on the loop froze hubs for 30 s every 4 hours. The job returns only what
  is kept (`collector._merge_newest_changes`).
- **Inside that job, no single C call over every row** (`list.sort`): it holds
  the GIL, so the loop stops anyway. `heapq.nlargest` lets go of it.
- **Pass `no_attributes=True`** when only states and times are read.

## The card

One per named integration, keyed by its integration link like
`integration_errors`, so its push stays one issue as the numbers move. It
needs, within 24 h, one freeze of 5 s or more or three of 1 s or more;
critical from 10 s, since that drops remote access and the app. Freezes
nobody was named for get a card only while no integration has one. It clears
24 h after the last freeze.

The sentence is for the owner: how often, how long, what stops working, what
to do. The file, line and domain mean nothing to most owners, so they go in
the finding's `technical` rows, collapsed under the text
(`panel/health-technical.js`); the Ask prompts always carry them.
