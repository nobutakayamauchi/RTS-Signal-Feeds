# Input to the local watch

Use UTF-8 JSON through stdin. These are illustrative records for the agent translating a buyer's criteria into a watch. The URLs below are fictional. Use real source URLs for actual buyer runs.

Settings, sent to watch.py save:

```json
{
  "schema": "rts.watch/v1",
  "topic": "Night shifts in Seto",
  "targets": [
    {"source":"Employer A17","item":"Care home A / A17","url":"https://example.invalid/facility/a17","query":"A17 guaranteed pay and parking fee","fields":["Pay per shift","Parking"]},
    {"source":"Board A17","item":"Care home A / A17","url":"https://example.invalid/board/a17","query":"A17 parking fee","fields":["Parking"]}
  ],
  "rules": [
    {"field":"Pay per shift","unit":"JPY/shift","op":"gte","value":25000,"level":"required"},
    {"field":"Parking","unit":"JPY/shift","op":"eq","value":0,"level":"required"},
    {"field":"Pay per shift","subtract":"Parking","unit":"JPY/shift","op":"gte","value":25000,"level":"preferred"}
  ]
}
```

One pass, sent to watch.py record:

```json
{
  "schema":"rts.signal-review/v1",
  "topic":"Night shifts in Seto",
  "checked_at":"2026-12-07T10:00:00+09:00",
  "searches":[
    {"source":"Employer A17","query":"A17 guaranteed pay and parking fee","url":"https://example.invalid/facility/a17","status":"checked"},
    {"source":"Board A17","query":"A17 parking fee","url":"https://example.invalid/board/a17","status":"checked"}
  ],
  "observations":[
    {"item":"Care home A / A17","source":"Employer A17","field":"Pay per shift","value":25000,"unit":"JPY/shift","better":"higher","certainty":"verified"},
    {"item":"Care home A / A17","source":"Employer A17","field":"Parking","value":0,"unit":"JPY/shift","better":"lower","certainty":"verified"},
    {"item":"Care home A / A17","source":"Board A17","field":"Parking","value":0,"unit":"JPY/shift","better":"lower","certainty":"verified"}
  ]
}
```

Each target source has one item and URL. Set its required fields to facts the buyer wants checked there. Use a distinct target for a different posting. Keep names and units constant across passes. A new watch name preserves history when the comparison scope changes. Use an explicit checked-at time for each new pass.

Use eq for an exact number or string, gte for an inclusive minimum, or lte for an inclusive maximum. Numeric amounts and subtraction must have the same units; use numeric JSON values. Use a separate field for a pay range ceiling. If a number's direction is ambiguous, mark it neutral. Required criteria control eligibility. Preferred criteria are shown separately. For a missing reading use null with certainty unknown. Allowed certainty values are verified, unknown, assumption and risk. Evidence marked verified means that specific source supports the reading. When a URL cannot be read, set the search status to blocked or pending and omit observations from it. A missing listing alone does not prove closure. Source agreement requires a fresh check of every involved or required source in the same pass.

For manual evidence, use a public source URL and the timestamp the supplied evidence actually represents. Ask for a date or source if missing. A buyer can provide changed pages as text in a later session. Share reports as outputs. Store buyer history privately.
