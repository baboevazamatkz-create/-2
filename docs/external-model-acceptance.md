# External-model acceptance (Windows, loopback only)

This is a separate opt-in path, not a global switch. The ordinary local command
handler continues to use the same authorization, evidence, original documents,
templates, RAG index, and validators. A model does not receive project context
automatically. An explicit POST to /api/p/{pid}/integrations/command has the
normal command parameters (query, automatic: true, optional version) plus
channel (selected connector ID) and authorizeQueryTransfer: true.
Display the selected hostname, exact input text and possible charge before
dispatch. Do not retry automatically. The response adds external (operation,
status, queryOnly). Validated means a bounded model output passed its
schema/anchor checks, not that the resulting draft was approved or that the
provider is factual. not_needed indicates local processing only; fallback
indicates no usable provider plan and deterministic local processing without a second LLM call. An explicit provider request never automatically chains to the local LLM; use the local command separately.

Only a query and static output schema leave BIS. Existing explicitly reviewed
excerpt selection uses the existing separate external chat and is not used for
this endpoint. MCP invocation is not an LLM completion provider. Existing
account/acceptance restrictions remain unchanged.

## Real provider acceptance

1. Create a synthetic test project in the isolated Windows loopback profile.
   Connect one provider via the UI, without collecting its key in chat or logs.
   Verify protocol and model string; set a daily limit of 6 calls and rates if
   known. Limit output to 768 tokens per structured call. No real documents.
2. Use one format check; note whether strict JSON works. With the same synthetic
   project and arbitrary unseen questions, compare local and external command
   results for two semantic paraphrases not recognized by literal field rules,
   one two-clause correspondence request, one missing/ambiguous source.
3. Compare normal typed requests for AOSR, an arbitrary order, a table-backed
   demolition act, and current customer/organization details. They must use
   identical local facts/templates and not invoke the external API when no
   supported bounded operation is needed. Verify generated DOCX layout,
   existing native form identity, appropriate sources, no invented values or
   prior sample signatures and no silent training fallback.
4. Check each external.status, actual call count, usage where supported,
   latency, source citations and persisted draft text. A malformed provider
   response/limit must fall back; do not intentionally spend additional calls
   to manufacture errors if mocks already exercise this.
5. Only after separate authorization and reviewed content, test real selected
   excerpts through the existing explicit excerpt transfer workflow if needed.
   This endpoint never sends document excerpts or names, even if the question
   asks for a document-based answer. Do not assume a connector is compatible
   merely because its API is OpenAI-format; providers differ in strict JSON,
   token caps and model-specific parameters. Use Responses instead of Chat
   where a configured reasoning model rejects Chat max_tokens.

For an explicit source-free letter request, BIS now offers the provider only
server-minted complete paragraph layouts and validates the returned layout ID.
Invalid JSON or unknown IDs fall back to the literal request, never invented
text. Other letter requests still require exact user-text anchors. Provisional
search requires literal target coverage for explicitly named construction
operations; a similar action on another member should never be suggested even
when an embedding score is high.

## Transport and structured-response holdouts

The Chat, Anthropic Messages and Responses adapter families accept completed
assistant text, including compatible text blocks and non-answer reasoning
blocks. An explicit truncated, incomplete, refused or tool-bearing result is
not a usable text plan even when it contains well-formed JSON. Malformed,
ambiguous, deeply nested, non-finite or non-UTF-8 model data is rejected by
the boundary rather than raising an unhandled command error. Endpoints that
omit terminal metadata remain supported. Failed provider attempts are metered
once and use the deterministic fallback; there is no silent provider or local
LLM retry.

The adversarial HTTP fixtures exercise all three families with local fake
transports, synthetic sources and no real credentials. These tests demonstrate
protocol-level parity and safe failure behavior, not availability of every live
model or every provider-specific parameter.
