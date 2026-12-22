# CAPA: stalled chat streams and weak KB hits

**Date of incident:** 21 December 2026  
**System:** Ember on P1 (`192.168.1.177`), Ollama `qwen3.5-9b-4k`, `OLLAMA_NUM_PARALLEL=1`, Survival on  
**Document type:** Corrective and preventive action

## Incident

In Conversation #3 the same water-filtration prompt was sent twice, 20 seconds apart (`22:18:55` and `22:19:15`). After that, Ember had two live browser connections on `:8600` and two live Ollama connections on `:11434`. The first Ollama socket’s `Recv-Q` grew past 151 KB (~600 B/s) while Ember was not draining it. The second request stayed at 0 bytes. Neither turn saved an assistant reply.

Earlier in the same chat, the vague question `can you help me fix a system?` retrieved a Stack Exchange user profile (`User Bon Gart`) as the top Nomad hit. The reply quoted profile text such as `capacitor plague` and `not fit for use`.

## Verified root causes

1. **No conversation lock.** `POST /api/conversations/{id}/messages` inserted a user row and started a new Ollama stream even when that chat was already generating. A refresh or second tab could send again because the browser abort state lived only in page memory.
2. **Streams kept running after the client left.** `run_turn` was written to finish and save even if the browser disconnected. Stop/refresh aborted `fetch`, but the upstream urllib socket stayed open until Ollama finished. With one Ollama slot, the second request waited with 0 bytes received.
3. **Unread upstream data.** If the browser stopped reading, or the first generator stalled, Ember stopped calling `readline`. Ollama kept writing, so `Recv-Q` climbed. The only stream timeout was a 300 s idle timeout, which never fired while bytes were still arriving into the unread socket. There was no wall-clock cap.
4. **Inner generators were not closed promptly.** Closing the HTTP response did not reliably close `stream_chat` / `stream_ndjson`, so sockets and the conversation could stay wedged. Empty replies were saved only in `finally`, which never ran if the generator hung.
5. **KB retrieval had no hygiene filter.** Nomad search returned the top cosine hits with no score floor and no rejection of user-profile pages. A vague query could inject an off-topic bio into the prompt.

## Corrective actions

- One in-flight turn per conversation (`ember.gate.TurnGate`). A second send, including an identical resend, returns HTTP 409 with a Stop/wait message and does not insert another user row.
- One process-wide Ollama slot. A second chat waits briefly, then fails with a busy error instead of opening another upstream stream.
- `POST /api/conversations/{id}/stop` cancels the turn, closes the Ollama socket, and releases the lock. A dropped browser stream does not cancel generation.
- Stream reads poll about once a second, honor cancel, keep the idle timeout, and add a 600 s wall-clock timeout.
- `finally` paths always close generators, save a partial reply or `_(stopped)_` / error stub, and release locks.
- The composer ignores a second click while a send is starting, Stop calls the server, and a refresh of a busy chat shows “Still answering… Press Stop to cancel.”
- Message cleaning rejects empty/whitespace-only text, strips control characters, and bounds length and repeated-character spam.
- Nomad hits drop profile pages, scores below 0.42, and vague-query hits with no content-word overlap. If nothing remains, Ember answers without sources and says so.

## Invariants future changes must preserve

1. At most one generation may run for a conversation. Acquire the lock before inserting the user message.
2. At most one Ember→Ollama chat/embed/complete call may run at a time on this single-slot host.
3. Only explicit Stop (or idle/wall-clock timeout) may cancel generation and close the upstream socket. A browser disconnect, refresh, or tab close must let the turn finish and save; the client reloads or polls the busy chat.
4. Every stream path (chat, Commands, Investigate, action resume) must release the conversation lock in `finally`, including error and timeout paths.
5. Every Ollama stream needs an idle timeout **and** a wall-clock timeout. A slow trickle must not run forever.
6. A hung, cancelled, or failed turn must still leave a saved assistant stub so history stays paired and the chat is usable.
7. User text is untrusted: bound length, reject empty/control-only input, and never let a bad prompt crash the turn.
8. Knowledge-base hits are untrusted. Drop low-signal pages. If no good hit remains, degrade to a model-only answer.
9. Survival, Commands/SSH, and Investigate keep their existing approval and safety behavior. Hardening must not skip those checks.
10. The UI stays offline: no CDNs, and Stop/busy feedback must work from the same origin only.

## Manual P1 verification

1. Open a chat, send a prompt, and immediately click Send again. The second click must Stop or be ignored. The chat must not show two live replies.
2. Send a prompt, refresh the page while it is writing. Generation should keep running. The chat should show the still-answering state with Stop, then the saved reply. A new send must work after Stop or after the reply finishes.
3. Open the same chat in a second tab and send while the first tab is waiting. The second tab must get the busy message, not a second Ollama stream.
4. Click Stop mid-reply. Within a couple of seconds Ollama should drop the `:11434` connection (`ss -tn | grep 11434`), and the chat should accept a new message.
5. Ask `can you help me fix a system?` with Nomad selected. Sources must not include a `User …` profile page. If nothing relevant remains, the reply should proceed without those sources.
6. Confirm Survival, Commands, and Investigate still start, stream, and save as before.
