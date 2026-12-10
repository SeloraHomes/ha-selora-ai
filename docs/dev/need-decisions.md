# Decided needs

On a home past the cloud entity cap, need pinning (`intent._pinned_needs`)
keeps the devices a request needs but does not name: the door contact behind
"when the front door opens", the thermometer behind "when it's over 28
degrees". It reads the request against word tables that are English, so "quand
la porte s'ouvre" pinned nothing and on a big home the sensor sorted past the
cap. `need_decisions.py` asks the same question of Selora Cloud's decisions
route (`/api/v1/ai-gateway/v1/decisions`, OpenAI's `/v1/decisions` passed
through by Connect): one yes/no question per need, answered as a probability.

- **Added to the tables, never in their place.** The tables are exact where
  they hit and cost nothing; a decision fills what they cannot read. Pinning
  takes the union, and both feed the same `(device_classes, domains)`, so a
  need pins exactly what its word would.
- **Asked only where the cap can cut.** Below `_CLOUD_MAX_ENTITIES` every entity
  is in the prompt and pinning changes nothing, so `LLMClient._decided_needs`
  skips the call rather than add its round trip to every turn.
- **A hint, so it fails quietly.** Unsupported (`supports_decisions`, from the
  capabilities answer), slow (`AIGATEWAY_DECISIONS_TIMEOUT_S`), refused or
  malformed: the turn goes on with the tables alone. No retry.
- **A need is a question worded once.** The questions are identical on every
  call; only the request varies. A need that fires on unrelated requests is a
  question worded wrong ("power or energy use" read as "uses power" and fired
  on every request), fixed in its wording, judged in the eval.
- **The threshold leans to pinning.** A wrong pin costs a few slots in a cap of
  hundreds; a missed one leaves the model writing a trigger against an entity
  it never saw.
- **Judged in `tests/evals/test_need_decisions.py`**, over a few runs, on what
  the tables and the decision keep together. A request that loses its trigger
  on a hub becomes a case there first.
- **It reads the conversation, as Connect's manifest intent does.** The message
  and the two exchanges before it (`CONTEXT_MESSAGES`), earlier ones cut to
  their END (`CONTEXT_MESSAGE_CHARS`, where the offer a "yes" answers sits),
  the message itself whole. "oui vas-y" needs the motion sensor only through
  the question it answers. The cost: a "merci" after a door automation pins
  the door sensor too. Wording the questions to read only the last message
  stopped that and lost the follow-ups their needs, so it stays.
- **A pinned device leads the list.** Kept by kind, it scores 0 on the
  request's words, and at the end of a list of hundreds the model searched for
  it anyway: a whole model round, longer than the decision. A section naming
  the pinned devices did not help — told they were "found across the whole
  home", the model looked the other devices up instead. Judged in
  `tests/evals/test_big_home_automation.py`, which counts the searches. Not
  on a bounded local provider: its token trim keeps the head of the list, so
  there the pinned sensors would push out the devices the request names.
- Selora Cloud only.
