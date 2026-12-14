# Chatbot: choosing a language-model provider (decision for the team)

**Nothing is built for any provider.** The chatbot works today in retrieval-only mode (`CHATBOT_BACKEND=retrieval`, the default): it
composes answers from verified catalog rows and cites each one. A provider would only *rephrase* those same rows into smoother
sentences; it would not add knowledge. Whatever you choose, the code already guarantees: the question is masked (CNIC, phone, email,
roll number, marks) before it goes anywhere; the provider is called only when verified facts were found; it receives only the masked
question plus the retrieved fact text (university and program data, no student data); and its reply is discarded if it contains a
number or link that is not in those facts. Cost figures below are rough orders of magnitude, so check each vendor's current price list.

Each question is about 500 to 1,500 tokens in and 100 to 300 out.

| Option | Cost per question | What leaves the server | Setup effort | Notes |
|---|---|---|---|---|
| **Stay retrieval-only** | none | nothing | none (done) | Stiffer wording, handles only the topics in the catalog; no paraphrase of messy questions. |
| **Hosted API (Anthropic, OpenAI, Google)** | a fraction of a rupee to a few rupees at current small-model prices | masked question + public catalog facts, sent to a foreign company over HTTPS. Check each vendor's data-retention and training terms; use a zero-retention or business tier | small: an API key, one adapter function, a monthly spend cap | Best language quality. Needs a card/billing and outbound internet. Pakistani students' questions cross a border (privacy notice must say so). |
| **Hosted open model via a cloud (e.g. a managed endpoint)** | similar or lower | same as above, to that cloud | small to medium | Pick a region and terms you can accept. |
| **Self-hosted open model (on your own server)** | no per-question fee; a GPU or a slow CPU box costs monthly | **nothing**: it stays on your server | large: GPU server, model download, updates, monitoring | Most private; quality and speed depend on the model and the hardware. Hard for a student project's budget. |

**Suggestion:** keep retrieval-only for the pilot. If wording turns out to be a real problem, add one hosted provider behind a hard
spend cap, and update the privacy notice first. Tell me which one and I will write only that adapter (registered in
`api/chatbot.py` `PROVIDERS`).
