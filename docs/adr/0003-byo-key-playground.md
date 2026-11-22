# ADR 0003: Bring-your-own-key agent playground

Date: 2026-11-21. Status: accepted.

## Context

The site should let a visitor see a real LLM agent decide, but a full LLM run takes 4 to 7 minutes
and about $0.30, and the project owner's OpenAI key must never pay for visitors.

## Decision

- **One decision, not a run.** The visitor picks one recorded agent call from a recorded LLM run.
  The server loads that call's exact input from the run's event log and runs the same agent
  (instructions, tools, structured output) once. Recorded and new answers are shown side by side.
- **The visitor's key only.** It arrives in the `X-OpenAI-Key` header and is used on an
  `AsyncOpenAI` client built for that request. The LLM backend factory is not used, because it
  reads the process-wide `OPENAI_API_KEY`, which would mix visitors on a shared instance. SDK
  tracing is off, since its exporter would use the server's credentials.
- **Never stored, logged or echoed.** OpenAI errors are mapped to fixed messages (401, 403, 429,
  502 with only the exception class), because provider messages can quote the key. Sentry events
  pass through a regex that removes anything shaped like a key.
- **The event-log URL comes from Postgres, never from the client,** so the endpoint cannot be
  turned into a fetch-any-URL proxy.
- **Rate-limited per IP** like new runs, because each call holds a function for several seconds.

## Consequences

- The playground only works for the 40 recorded LLM runs; the rule-policy runs have no model to ask.
- Models are an allowlist (`gpt-4.1-mini`, `gpt-4.1`, `gpt-4.1-nano`).
- Tests swap the OpenAI model for the offline `PolicyModel`, so the real agent and tools run on a
  real recorded input without the network; the OpenAI path itself is checked only by the e2e test
  (a rejected key).
