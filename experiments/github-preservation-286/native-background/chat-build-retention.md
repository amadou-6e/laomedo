# Native AG-UI chat after build retention

Run `chat.py` with the inspector directory, synthetic capture path, `agui`, a
synthetic UUID, the number of turns, and the per-vertex build retention limit.
The ordinary case uses 51 turns with a limit of 50. The small regression uses
two turns with a limit of one. Use the same clean temporary environment and
pinned native application modules as the other background probes. The raw
synthetic capture destination should be outside the checkout.

The `62d7389660e6d7813f9f22fd11b18b27d8262dd7` baseline accepted two runs under
ordinary retention. At 51 turns, the oldest job lost both builds while all
663 events, 102 messages, 102 spans, and 102 transactions remained. Admission
refused the events, spans and transactions. The accelerated run reproduced the
same refusal with two turns.

The exact installed `bb6f0a2f31bdb80ac19a530f394501da90e1d269` candidate
(`4f736362620bdbfa7c37a0d4a562a331997f7da60eb9be0a988566c721e13162`)
admitted the fresh ordinary-retention database with all 51 jobs and only the
100 builds still retained by Langflow. The attached aggregate file contains
counts and classifications only. No source was changed during inspection.
The focused Windows preparation test separately checks exact retained row
values and original source/backup equality. No model or GitHub call was made.

## Both pinned background protocols

The Langflow protocol reproduced the same refusal under accelerated retention.
Its retained `end_vertex` frame also holds the display YAML. The final installed
candidate `a0edc7a36b8c3097e57427f1b57318a9be807c4a` verifies that display
against the exact native renderer before admitting the output. Its wheel
SHA-256 is `5d28eb3669d7383d359fbebc69f0bfbd168561608d8173f937954805b6f43394`.
Fresh runs with the archived probe admitted 51 jobs for each protocol at default
retention, with 100 remaining builds, 102 messages, 102 spans, and 102
transactions in each. AG-UI stored 663 events and Langflow stored 408 events.
The focused installed preparation checks retain both accelerated cases without
recreating pruned build entries.
