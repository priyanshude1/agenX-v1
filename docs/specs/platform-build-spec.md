# Personal AI Platform: Build Specification

Dec 12, 2026 · @Priyanshu

## 1. Purpose, scope and fixed decisions

One multi-user platform, deployed on a small cloud VM for about 20 EUR in total, with four modules (expense tracker, capture and Gmail, study helper, job manager v2) behind one Telegram bot and one web dashboard. It exists to give you daily utility and to cover your list of project aims: LangChain, LangGraph, LangSmith, MLflow, evaluation, guardrails, failsafes, multi-agent and multi-tool design, RAG, MCP, cloud deployment with several users, SQL, systems basics, Docker, CI and automation with n8n.

| Decision | Choice |
| --- | --- |
| Front door | Telegram bot (text, voice notes, photos) plus a web dashboard |
| Users | You plus a few invited friends; no public signup |
| Login | Sign in with Google |
| Models | Claude Haiku by default, Sonnet only for hard steps; per-user and global spend caps |
| Hosting | One small VM in Germany, Docker Compose, Caddy for TLS and routing, cheap domain |
| Repository | Public; personal data, prompts and secrets stay in private config |
| Job manager | Rebuilt cleanly on LangChain and LangGraph; discovery, scoring and drafting; you submit applications yourself |
| Expenses | Bank alert emails from Gmail; original currency stored per transaction; one editable category list |
| Gmail | Read alerts, draft replies in your tone, send only after approval in Telegram, track recruiter mail |
| Capture | Telegram reminders plus Google Calendar events, shopping lists and notes |
| Study | Study playlist and Telegram links as inputs; transcripts where they work, your own notes as fallback; topic graph for suggestions |
| Build order | By complexity: core, expenses, capture and Gmail, study, job manager discovery |
| Quality bar | Evals, CI gate and load test depth decided as development speed allows |

Out of scope for version one: bank APIs, Chrome extension for watch tracking, Kubernetes beyond a local or single-node experiment, browser auto-filling of application forms, public signup.

## 2. Architecture overview

All traffic enters through one authenticated gateway and one router agent, so every module shares login, budgets, tracing and storage.

&#91;embedded content: architecture · 4 inputs, 1 gateway, 1 router, 4 modules, shared data\]

External services sit outside the box: Gmail and Google Calendar (OAuth), the YouTube Data API, the Bundesagentur für Arbeit and Arbeitnow job sources, company career pages, and the model provider. Each is reached through a small tool wrapper with a timeout, retry limit and its own error type, so a failing service degrades one feature, not the platform.

## 3. Shared core: auth, tenancy, data, budgets, observability

The core is built first and every module plugs into it; no module touches login, spend limits or tracing on its own.

**Auth and linking.** Google sign-in (OIDC) creates the user. The dashboard shows a one-time code that the user sends to the Telegram bot, which links the chat to the account. Google OAuth tokens for Gmail and Calendar are stored encrypted, with the key kept outside the database and outside the repo.

**Tenancy.** Every table has a `user_id`. Postgres row-level security is enabled, and each request sets the current user in the database session. A test suite proves that user A cannot read or write user B's rows through the API, the agents or the vector search.

**Core tables.**

| Table | Holds |
| --- | --- |
| users | Google subject, email, locale, created date, status |
| telegram\_links | chat id, user id, linked date |
| oauth\_tokens | provider, scopes, encrypted refresh token, expiry |
| llm\_usage | user, module, model, input and output tokens, cost, trace id |
| approvals | pending action (send mail, create event), payload hash, status, decided date |
| audit\_log | who or what did which action, with ids and timestamps, no message bodies |
| documents and chunks | source, module, text, metadata, embedding (pgvector), user id |

**Budgets.** Every model call goes through one wrapper that records usage and checks two caps before calling: a per-user daily cap and a global monthly cap. At the cap the wrapper refuses and the user gets a plain message; it never silently downgrades quality. Default model is Haiku; a module may request Sonnet for named hard steps only, and the wrapper logs when it does.

**Background work.** A worker process with a Redis queue (arq) runs scheduled and slow jobs: alert parsing, discovery, transcript fetching, evals. The API stays responsive because it only enqueues. Blocking libraries run in a thread pool; I/O-bound calls use async.

**Observability.** LangSmith traces every agent run with module and user hash as metadata (no raw personal text in metadata). MLflow records eval runs and prompt versions. A health endpoint and a daily heartbeat job report queue depth, last successful ingest per source and spend so far.

## 4. Module: Expense tracker

Bank alert emails become a verified ledger. The balance printed in each alert is used to prove that no transaction is missing.

**Ingestion.**

1. A Gmail filter labels alerts from the bank's exact sender address (label `bank-alerts`). The platform reads only that label.
2. A parser per bank extracts amount, direction, counterparty or UPI reference, date and balance. Regex handles known templates; a small model with a strict output schema handles unknown formats.
3. Each mail is checked for sender and authentication results before parsing. Links are never opened.
4. Insert is idempotent on Gmail message id plus transaction reference.
5. Further sources plug into the same interface later: SMS, push notification text, CSV import, receipt photo. All produce one common transaction record.

**Data model.**

| Table | Key fields |
| --- | --- |
| accounts | user, bank, label, currency, last known balance |
| transactions | account, amount, currency, direction, counterparty, date, balance after, source, source id, category, confidence, status |
| categories | user, name, parent, editable list seeded with a default set |
| merchant\_memory | user, normalised merchant, category, times confirmed |
| recurring | user, counterparty, period, expected amount, next date |

**Reconciliation.** For consecutive transactions on one account, previous balance plus or minus the amount must equal the new balance. A mismatch opens a gap record ("a transaction between X and Y is missing") and notifies the user. The share of transactions that reconcile is the module's headline quality metric.

**Categorisation.** Order of attempts: exact merchant memory, then a retrieval of the user's similar past transactions with their categories, then a small model choosing from the user's own category list. Below a confidence threshold the bot asks one question with buttons; the answer updates merchant memory.

**Agent graph (LangGraph).** parse, validate, dedupe, categorise, then either store or ask. Failures route to a dead-letter table with the raw mail id and error, never dropped.

**Telegram.** Confirmation line per transaction when uncertain, weekly summary, budget alerts per category, and plain questions answered by SQL over the ledger (for example spend on groceries in a month). Counting and summing are never done by the model.

**Dashboard.** Monthly spend by category, balance over time, recurring charges list, gap list, and a table editor for corrections.

**Privacy.** Balances and account digits are redacted before any text reaches a model. Stored balances are visible only to the owning user.

**Acceptance.** On at least 100 real alert mails, parse accuracy on amount and direction is above 99 percent; reconciliation flags a deliberately deleted alert; the same mail processed twice creates one row; a spoofed sender is rejected.

## 5. Module: Capture and Gmail

Any text, voice note or photo sent to the bot becomes a list item, a reminder, a calendar event, a note or an email draft. Nothing that leaves the platform (mail, calendar event) happens without an approval.

**Multimodal input.** Telegram delivers text, voice notes and photos. Voice goes through speech-to-text and then follows the text path. Photos go to a vision model that classifies them (receipt, letter, posting screenshot, other) and routes them to the right module. The router agent chooses the module and the intent.

**Capture intents.**

| Intent | Result | Needs approval |
| --- | --- | --- |
| Shopping or to-do list | Items added to a named list, readable and tickable in Telegram and on the dashboard | No |
| Reminder | Stored with a due time; delivered as a Telegram message by the scheduler | No |
| Calendar event | Parsed title, date, time, duration; created in Google Calendar | Yes, one-tap confirm showing the parsed event |
| Note | Saved, summarised, embedded for search | No |

Ambiguous times ("Friday") are resolved against the user's locale and time zone, and the parsed result is always shown back before an event is created.

**Gmail abilities.**

1. **Read bank alerts:** covered in section 4.
2. **Recruiter and application mail tracking:** a label-based read of job-related mail updates application status in the job manager (applied, confirmed, interview, rejected) and replaces the manual inbox check.
3. **Draft replies in the user's tone:** a message in the inbox triggers a draft. The draft agent retrieves the user's most similar past replies (style index), the relevant facts (facts index, availability, project evidence) and the thread so far, then writes a draft saved to Gmail Drafts and sent to Telegram.
4. **Send after approval:** Telegram shows the draft with Send, Edit and Discard. Send creates an approval record; only an approved record can trigger the send tool.

**Send safeguards.**

- The send tool accepts only a draft id that has an approved record with a matching payload hash; editing the draft invalidates the approval.
- Daily send limit per user and a global kill switch in the database.
- New recipients are flagged in the approval message.
- Incoming mail is untrusted input. Its text is passed to the model as quoted data, the model has no tool that can send or change settings in the same step, and the output is a draft only.
- Gmail scopes are requested per feature, narrowest first.

**Scopes and users.** For invited friends the Google app stays in testing mode with each friend added as a test user. Public use would need Google's app verification for Gmail scopes; this is out of scope.

**Acceptance.** A voice note "remind me to call the bank tomorrow at 5" creates the right reminder; a photographed event poster creates a correct calendar entry after confirmation; a hostile email containing instructions produces a normal draft and no other action; a draft edited after approval cannot be sent without a fresh approval.

## 6. Module: Study helper

Videos you save become tagged topics, short revision notes and spaced quiz questions, and the topic map drives what to watch next. YouTube resumes a video where you stopped when you open its link while logged in, so the app only stores and opens links.

**Inputs.** A Study playlist on YouTube, polled through the official API with the user's read permission; links pasted into Telegram. A Chrome extension and a history export are later options.

**Pipeline per video (LangGraph).**

1. Fetch title, channel, duration and description from the API.
2. Try to get captions through the best available method. If that fails, mark the video as having no transcript and ask for a short note (text or voice) about what was learned.
3. Extract topics from transcript or note, mapped to nodes of the topic graph. Unknown topics are proposed as new nodes and held for the user's confirmation.
4. Write a short revision note with timestamps where a transcript exists.
5. Generate quiz questions, each tied to the source chunk it came from.
6. Schedule reviews with a spaced repetition algorithm (FSRS or SM-2).

**Topic graph.** Nodes are topics (chunking, embeddings, vector stores, retrieval, reranking, evaluation and so on) with prerequisite edges. It is seeded from a curated roadmap file in the repository and extended by the model with user confirmation. Each user has a status per node: unseen, seen, practised, strong.

**Suggestions.** The suggester finds nodes whose prerequisites are met and which are not yet strong, picks the most relevant to the user's goal (an AI engineer track by default), then searches YouTube for videos on that node. A model ranks candidates by level, duration, channel history and match to the node; the top few go to Telegram with a one-line reason. It only knows videos the user has saved or sent; it cannot see viewing outside those channels.

**Opening a video.** Each suggestion and each revision card carries the plain video link; the dashboard has a Continue list of the latest saved videos.

**Quizzes.** A daily Telegram quiz of due questions with multiple choice and short answer. Answers are graded against the source chunk, results update the node status and the review schedule. Revision notes are readable on the dashboard per topic.

**Data model.**

| Table | Key fields |
| --- | --- |
| videos | user, video id, title, channel, duration, saved date, transcript status |
| topics | id, name, parent, prerequisites, seeded or user-added |
| user\_topic | user, topic, status, last reviewed |
| notes | video, topic, text, source chunk ids |
| questions | topic, video, prompt, answer, source chunk id, difficulty |
| reviews | user, question, due date, interval, last result |

**Acceptance.** A saved video with no transcript and a voice note produces tags, a note and at least five grounded questions; a video on chunking leads to a vector-store suggestion; a wrong quiz answer comes back sooner than a correct one; every question shows its source chunk.

## 7. Module: Job manager v2

A rebuild of JAM on LangChain and LangGraph that finds roles, scores them against a profile, drafts grounded application documents and tracks outcomes. The user logs in, accepts terms and presses submit; the platform never does those steps.

**Sources.**

| Source | Access | Notes |
| --- | --- | --- |
| Bundesagentur für Arbeit Jobsuche | Unofficial public endpoint with a published client key | Largest pool; may change without notice, so wrap it behind one adapter |
| Arbeitnow | Free public JSON API | Link back to the source as its terms ask |
| Company career pages | Public ATS endpoints (Greenhouse, Lever, Ashby, SmartRecruiters, Personio and similar) by company slug; scheduled page checks for the rest | The user supplies the list of company links |
| Adzuna | Free API key, limited calls | Optional, useful for salary context |

LinkedIn and Indeed are not scraped.

**Agent graph (LangGraph).**

1. Discovery workers fetch new postings per source on a schedule and normalise them to one record.
2. Dedupe by source id, URL and a fuzzy title plus company key.
3. Cheap filter: keywords and language, then embedding similarity to the profile.
4. Scorer (small model, strict schema): fit score, reasons, hard blockers, required language, location and work mode.
5. Top picks go to Telegram with a one-line reason each; the user approves, skips or snoozes.
6. For an approved role, the evidence retriever pulls matching project chunks from the facts index; the drafter writes the letter and CV focus lines using the style index; the critic checks grounding and rules.
7. Draft is saved; the user asks for the letter, CV or packet files as in the current workflow.
8. Gmail tracking updates the status of each application (section 5).

**Drafting rules held as configuration, not in the public repo.** Language follows the posting; never-claim list of tools and skills; fixed availability line; links; words to avoid; target length. The public repository ships the mechanism and a synthetic example profile; the real profile, facts and letters live in private config mounted on the server.

**Grounding check.** The critic splits the draft into claims and requires each to point to a retrieved fact chunk. Unsupported claims and never-claim terms fail the draft and trigger one regeneration; a second failure goes to the user with the problems listed.

**Data model.**

| Table | Key fields |
| --- | --- |
| postings | source, source id, company, title, location, language, text, first seen, status |
| scores | posting, user, score, reasons, blockers, model version |
| applications | user, posting, status, dates, channel, notes, mail thread ids |
| drafts | application, kind, text, evidence chunk ids, check results |
| companies | user, name, careers URL, ATS type, slug, check interval |

**Acceptance.** A new posting on a watched source appears in Telegram within the scheduled interval; a deliberately seeded false claim in a draft is caught by the critic; the same posting from two sources produces one candidate; a rejection mail updates the right application.

## 8. RAG design

Retrieval is used where the answer must come from the user's own text, and not where a database query is more accurate. All indexes live in one Postgres with pgvector, with keyword search alongside vectors and every row tagged with its user.

| Index | Content | Used by | Why retrieval |
| --- | --- | --- | --- |
| Facts | Each project and experience as small chunks with tags (what, tools, role, outcome, limits) | Job drafts, email drafts | Keeps claims accurate and checkable |
| Style | The user's own letters and sent emails | Job drafts, email drafts | Gives tone from real examples without fine-tuning |
| Study | Transcript chunks, notes, questions | Quizzes, revision notes | Grounds questions in the source |
| Notes | Saved notes and documents | Capture search | Finds what was saved |
| Merchant memory | Past categorisations | Expense categoriser | Reuses the user's own decisions |

**Retrieval method.**

1. Hybrid search: keyword plus vector, merged.
2. Query built from the task, not the whole input: for a job, each requirement is searched separately.
3. Optional reranking step if measured retrieval quality needs it.
4. Chunks carry metadata (module, tags, date, source) and results are filtered by user before ranking.

**Where retrieval is not used.** Totals, counts and spend questions are answered by SQL over the ledger. Dates and amounts come from structured fields.

**Facts index format.** One chunk per claim-sized fact, written by the user in plain language, with tags for skills and a `never_claim` flag for items the user does not have. The never-claim list is a separate structured list checked by the critic as well as retrieved context.

**Style index rules.** Retrieved examples set tone and sentence shape only. The drafter is told not to copy phrases from them, and a check rejects drafts that repeat long sequences from a style example or from the posting.

**Measurement.** A labelled set pairs each test requirement with the chunk ids that should be retrieved. Metrics: hit rate at k and mean reciprocal rank for facts; grounding rate of claims in drafts; question-source agreement for study.

## 9. Framework map and MCP

Each framework is used where it does a job that plain code would do worse, and the README states why.

| Tool | Used for | Not used for |
| --- | --- | --- |
| LangGraph | Stateful flows with branches, retries, checkpoints in Postgres and human approval interrupts: router, expense pipeline, study pipeline, job graph, send approvals | Simple one-step calls |
| LangChain | Model wrappers, structured output, retrievers over pgvector, tool definitions, document loaders | Orchestration that LangGraph already owns |
| LangSmith | Traces of every agent run, datasets and evaluators for regression tests | Storing raw personal text in metadata |
| MLflow | Experiment tracking for eval runs, comparing prompt and model versions, a prompt registry | Runtime request handling |
| n8n | Schedules, webhooks, Gmail and Calendar triggers, notifications, glue between services | Core reasoning or data logic |
| FastAPI | API, webhooks, auth, streaming responses (SSE) | Long jobs, which go to the worker |
| Postgres and pgvector | All relational data, vectors, checkpoints, audit log | Queue and cache |
| Redis and arq | Background queue and scheduled jobs | Durable data |
| Caddy | TLS, routing, rate limiting at the edge | Application logic |

**MCP.** Two small servers built with FastMCP:

1. **Notes and study server:** search notes, list due reviews, add a note.
2. **Jobs server:** list new candidates, show a draft, read application status.

Both require a per-user token and expose read tools plus a few tightly scoped write tools. n8n consumes them through its MCP client node, and the platform's own agents consume at least one of them through the LangChain MCP adapters, so the protocol is exercised in both directions. Claude Desktop or Claude Code can connect to the same servers for personal use.

**Low-code tools.** n8n is the main automation tool. One flow (for example the daily briefing trigger) is rebuilt in Make to compare the two. Power Automate and Copilot Studio are out of the first version because they need a Microsoft tenant; add them only if a trial or developer tenant is available.

## 10. Guardrails and failsafes

Each risk has a named control and a test that proves it works.

| Risk | Control | Test |
| --- | --- | --- |
| Prompt injection from mail, web pages, postings, transcripts | Untrusted text passed as quoted data; steps that read it have no side-effect tools; outputs are schemas | Injection test set; no unapproved action occurs |
| Sending or creating something wrongly | Approval record bound to a payload hash, recipient flag, daily limit, kill switch | Edited draft cannot send on old approval |
| Personal data reaching models or logs | Redaction of account digits, balances, ids and third-party data before model calls; no message bodies in logs or trace metadata | Redaction unit tests and a log scan in CI |
| Cross-user data leak | Row-level security, user filter before vector ranking, per-user MCP tokens | Isolation tests across API, agents and search |
| Spoofed bank or recruiter mail | Exact sender match, authentication result check, links never opened | Spoofed fixtures rejected |
| Hallucinated claims in drafts | Facts index, per-claim grounding check, never-claim list | Seeded false claim is caught |
| Wrong extraction (amounts, dates) | Strict schemas, balance reconciliation, confirm button when unsure | Reconciliation catches a deleted alert |
| Runaway cost | Per-user and global caps, small default model, no silent upgrades | Cap reached produces refusal and a message |
| Source or API outage | Timeouts, bounded retries with backoff, fallback model chain, cached last good result, error shown per feature | Simulated outage degrades one feature only |
| Duplicate or lost events | Idempotency keys on webhooks and ingestion; dead-letter table with replay | Replayed webhook creates no duplicate |
| Silent failure | Daily heartbeat per source, alert when an expected source is silent | Stopped source triggers an alert |
| Abuse by invited users | Rate limits, per-user quotas, audit log, account disable | Limit test under load |

**Human approval points.** Sending mail, creating calendar events, deleting data, adding a new company to watch, and adding facts to the facts index all require an explicit approval from the owning user.

**Scope discipline.** Each agent gets only the tools its step needs. The email draft agent cannot send. The expense categoriser cannot read mail. The study module cannot reach Gmail.

## 11. Evaluation and CI

Evaluation is written before each module's agents, using synthetic or anonymised data so the public repository can hold the test sets.

| Module | Eval set | Metrics |
| --- | --- | --- |
| Expenses | Synthetic bank alert mails in several formats, with spoofed and malformed ones | Field accuracy, reconciliation rate, category accuracy, spoof rejection |
| Capture | Utterances with expected intents, dates and times, in text and transcribed voice | Intent accuracy, date and time accuracy, approval required when it should be |
| Gmail drafts | Synthetic threads with expected facts and tone examples | Fact grounding, style similarity judged against a rubric, no side effects on hostile mail |
| Study | Short transcripts and notes with expected topics | Topic tagging accuracy, question grounding, answer-key correctness |
| Jobs | Postings with labelled fit, drafts with seeded false claims | Score agreement with labels, retrieval hit rate, grounding catch rate |
| Retrieval | Requirement-to-chunk labels per index | Hit rate at k, mean reciprocal rank |
| Security | Injection and isolation suites | Zero unapproved actions, zero cross-user reads |

**Tools.** LangSmith datasets and evaluators run the suites; MLflow logs each run with the prompt version, model and metrics so versions can be compared. Model-graded checks use a fixed rubric and a pinned judge model, and a sample of judge results is checked by hand.

**CI (GitHub Actions).**

1. On every pull request: lint, type checks, unit tests, isolation tests, redaction tests and a build of the images.
2. On changes to prompts, models or retrieval: the eval suites run and the job fails if a metric falls below its stored threshold or drops by more than an agreed margin against the last main run.
3. On merge to main: build, push images and deploy to the VM over SSH with a health check and automatic rollback if it fails.

Eval runs use a small model and small sets so a full run stays within a few cents.

**Load test.** A Locust or k6 script exercises the API, webhook ingestion and the worker queue with a stated number of simulated users. Report requests per second, p95 latency and the point where it degrades, on the real VM size. These are the numbers quoted in the README.

## 12. Deployment and cost

One small VM in Germany runs everything with Docker Compose. Check current prices before ordering; the figures below are estimates from memory.

**Services in Compose.** caddy, api (FastAPI), worker (arq), redis, postgres with pgvector, n8n. MLflow runs on the development machine with results stored in files, to keep the VM light. LangSmith is a hosted service on its free tier.

**Budget.**

| Item | Estimate for the project period (EUR) |
| --- | --- |
| VM, small shared-CPU size with about 4 GB RAM, two months | 8 to 12 |
| Domain | 1 to 10, depending on the extension |
| Model tokens, Haiku by default, development and evals | 6 to 8 |
| Buffer, left unspent | at least 2 |

The total stays near 20 EUR if development uses free tiers or local models for experiments and the spend caps are set in both the model console and the app.

**Hardening.** SSH by key only, firewall allowing only 80, 443 and SSH, automatic security updates, no database or n8n port exposed publicly, n8n behind login, secrets in an environment file outside the repository, container images pinned.

**Backups.** Nightly database dump stored on the VM and copied weekly to the owner's computer; one restore is tested before invited users join.

**Environments.** Local Compose for development, one production VM. No separate staging server at this budget; migrations are tested locally first.

**Deploy pipeline.** GitHub Actions builds images, runs checks, pushes to a registry, and the VM pulls and restarts with a health check and rollback (section 11).

**Kubernetes stretch.** After Compose is stable, run the same images on a local kind cluster, then on k3s on a single VM if resources allow, with manifests in the repository. Managed Kubernetes is outside the budget.

## 13. Build order, milestones, acceptance tests

Stages run in this order, by complexity and daily value. Each stage ends with its exit test passing and a short written explanation of how it works, in the builder's own words, before the next stage starts.

| Stage | Build | Exit test | Explain it |
| --- | --- | --- | --- |
| 0. Repository and skeleton (days 1 to 2) | Monorepo, Compose with api, worker, redis, postgres, caddy; CI with lint and tests; local run | One command starts everything; CI green | How a request travels from Caddy to the database |
| 1. Core (days 3 to 6) | Google sign-in, users, row-level security, Telegram linking, usage wrapper with caps, tracing, audit log | Isolation tests pass; cap refuses the next call | How row-level security and the usage wrapper work |
| 2. Expenses (week 2) | Gmail label read, parser, ledger, reconciliation, categoriser, Telegram questions, dashboard views | Expense acceptance tests (section 4) pass on real and synthetic mails | Why reconciliation proves completeness |
| 3. Capture and Gmail (week 2 to 3) | Router agent, voice and photo input, lists, reminders, calendar with approval, draft replies, send with approval | Capture and send acceptance tests (section 5) pass | How an approval record gates a side effect |
| 4. Deploy (week 3) | VM, Caddy TLS, hardening, backups, deploy pipeline with rollback, n8n flows live | Public HTTPS works; failed deploy rolls back; restore tested | What each exposed port and secret is for |
| 5. Study (week 3 to 4) | Playlist poll, links, pipeline, topic graph, quizzes, suggestions | Study acceptance tests (section 6) pass | How grounded questions and spaced review are scheduled |
| 6. Job manager v2 (week 4) | Sources, dedupe, scoring, facts and style indexes, drafting, critic, Gmail status tracking | Job acceptance tests (section 7) pass | How the grounding check decides a claim is unsupported |
| 7. Quality and write-up (rest of week 4) | Eval suites in CI, load test, MCP servers wired, README, architecture diagram, short demo | Load numbers recorded; eval gate blocks a deliberate regression | What the eval gate protects against |

**Order is flexible.** If a stage runs long, the cut line is: drop Study suggestions before Study quizzes, drop the Make comparison, drop k3s, and drop the load test depth last. The core, expenses, capture, deploy and a working job draft are the minimum for a complete platform.

**Working method with Claude Code.**

1. Give Claude Code this document and one stage at a time, with the stage's exit test as the definition of done.
2. Ask for the tests and the eval set first, then the implementation.
3. After each stage, read the code and write the explanation before moving on. A stage you cannot explain is not finished.
4. Keep pull requests small and run CI on each.
5. Never put real personal data, prompts or secrets in the repository.

## 14. Open items and risks

These are decided or checked when their stage starts.

| Item | Why it is open | When to settle |
| --- | --- | --- |
| Bank alert format | Parser needs one real sample per bank, with account digits and balances blanked | Stage 2 |
| Prices and quotas | VM, domain, model and API prices and free-tier limits were estimated from memory | Before ordering anything |
| Bundesagentur endpoint | Unofficial; may change or restrict use | Stage 6, behind an adapter |
| YouTube transcripts | Fetching public captions is unofficial and may be blocked from a cloud server | Stage 5; fallback is the user's own note |
| Google app mode | Gmail and Calendar scopes stay in testing mode with listed test users; limits and token lifetime in testing mode must be checked | Stage 3 |
| Invited friends' data | Storing other people's mail-derived data needs their clear consent, a short privacy notice and a delete-my-data function; this is not legal advice | Before inviting anyone |
| Study playlist access | Needs the user's YouTube read permission and API quota budgeting | Stage 5 |
| Telegram limits | Bot rate limits and file size limits for voice and photos | Stage 3 |
| Move to Germany | German banks differ in alerts; the ingestion interface already allows CSV or notification sources | After the move |
| Time zones | Reminders and events must follow the user's current time zone when moving between countries | Stage 3 |
| Public repository hygiene | A secret scan in CI and a rule that real facts, letters and prompts stay in private config | Stage 0 |

**Main risks.** Scope is large for three to four weeks, so the cut line in section 13 is binding. Sending mail and creating events carry the most real-world risk, so those features ship only after the approval tests pass. Retrieval quality and grounding checks decide whether job drafts are trustworthy, so those evals come before the drafting agent.
