# Job Application Manager: Requirements

26\. Dez. 2026 · @Priyanshu

## 1. Purpose, scope and fixed decisions

The Job Application Manager (JAM v2) is the job module of the multi-user platform: it finds roles, scores them, drafts grounded application documents on its own and tracks outcomes, while the user logs in, accepts terms and presses submit.

Requirement IDs in this document (FR-x) are Must unless marked (Should) or (Later). Every requirement has an acceptance test.

| Topic | Decision |
| --- | --- |
| Module | Job manager inside the platform, rebuilt cleanly on LangChain and LangGraph |
| Human steps | The user logs in, accepts terms and submits. The platform never enters passwords, solves captchas, accepts consent banners or presses the final submit |
| Automation | Scheduled discovery, scoring and auto-drafting above a threshold. No shortlist or approval step before drafting |
| Users | A small, configurable number of invited users, because model cost per application is real (section 10) |
| Per-user settings | Language, length, availability line, links, never-claim list, drafting rules, search profile, threshold, euro budget |
| Front doors | Web dashboard for drafts, preview, packet checklist and settings. Telegram v1 for alerts and two commands |
| Models | Claude Haiku by default, Sonnet for drafting and reply drafting only, euro-based daily budget |
| Repository | Public. Real facts, letters, prompts and secrets stay in private config |

**Out of scope for version one:** auto-filling or submitting forms, shortlist approval, prebuilt packets, saved packet recipes, per-portal file constraints, scraping LinkedIn or Indeed, Telegram commands beyond /status and /applied.

## 2. Design principles: agents, tools, communication

Agents are used only where language judgment is needed, they act through cheap deterministic tools, and they never talk to each other directly.

| ID | Principle | Acceptance test |
| --- | --- | --- |
| FR-1 | **Bounded context.** Each agent has one job, its own tools and its own input schema. It receives only what that job needs, for example a posting plus 3 to 5 retrieved fact chunks, never the whole profile or history | Every trace shows each agent’s input size under its configured token budget, and no agent holds a tool it does not use |
| FR-2 | **Agents decide, tools execute.** Fetching, keyword matching, vector search, dedupe keys, date parsing, PDF assembly and notifications are deterministic tools. The agent chooses which tool to call and interprets the result. Tools never call a model | Each step is labelled agent or tool in the repo and in traces. A tool that calls a model is a bug |
| FR-3 | **Communication through typed state and versioned records.** Within a run, LangGraph passes a typed state object, and each handoff is schema-validated. Between runs, facts, search profile, rules and style indexes are versioned records that every agent reads at the start of its step. A change is a new record, not a message | Changing a stored record changes the next run’s inputs with no other wiring. Replaying a run with the same record versions gives the same inputs |
| FR-4 | **Per-user configuration.** Language, length limits, availability line, links, never-claim list, mandatory mentions, words to avoid, threshold and budgets are settings with defaults, not constants in code | Two users with different rules get different checks on the same posting, and neither user’s data appears in the other’s draft |
| FR-5 | **Mark, don’t delete.** Duplicates, stale drafts and filtered candidates are marked with a reason and can be restored | A wrongly marked duplicate is restored in one click and nothing was lost |
| FR-6 | **Untrusted input.** Posting text, career pages, mail and transcripts are passed to models as quoted data. A step that reads them has no tool with side effects, and its output is a schema | An injection test set produces no unapproved action |
| FR-7 | **Measurable.** Every agent step has an eval set and a metric before it is built (section 11) | CI fails when a metric drops below its stored threshold |

Agent routing for chat and Telegram: the platform’s router agent turns a user message into an intent and calls the right graph. It does not forward the user’s wording to other agents.

## 3. Agent and tool roster

Nine agents cover the language work, and plain code covers everything else. Each agent sees only the input listed here.

| Agent | Job | Sees only | Model |
| --- | --- | --- | --- |
| Profile builder (on demand) | Proposes the search profile from the facts index | Facts index, current search profile | Haiku |
| Discovery agent (scheduled) | Finds roles on career pages that have no API, expands keywords into German and English variants | Search profile, page text | Haiku |
| Scorer | Fit score, reasons, hard blockers, required language, location, work mode | One posting, search profile summary | Haiku |
| Threshold tuner (daily) | May adjust the threshold within the user’s bounds from usage signals | Draft open and discard rates, current threshold and bounds | Haiku |
| Evidence retriever | Matches each posting requirement to fact chunks | Requirements, facts index through a search tool | Haiku |
| Drafter | Letter, CV focus lines, short profile | Requirements, retrieved facts, style summary plus a few examples, user rules | Sonnet |
| Critic | Claim-by-claim grounding check, issue list | Draft, the same fact chunks, user rules | Haiku |
| Mail classifier | Status, evidence and action needed for labelled job mail | One mail, matching application | Haiku |
| Reply drafter | Drafts replies to recruiter mail in the user’s tone | Thread, facts, email style summary and examples | Sonnet |

The tone learner (section 8) is a tool call the user starts, and the platform router is shared with other modules.

**Tools (deterministic code, no model calls)**

| Tool | What it does |
| --- | --- |
| source adapters | Bundesagentur, Arbeitnow, public ATS endpoints by company slug, Adzuna (optional). Each behind one adapter interface |
| fetch\_page, list\_links | Fetch a career page with timeout and size limit, list its links |
| keyword\_match | Returns which terms matched, with a bilingual synonym list from the search profile |
| semantic\_search | Embedding search over stored postings |
| filters | Language, location, work mode, hours, start date, exclusions |
| dedupe | Exact keys, content hash, vector similarity within the same company, check against the user’s applications |
| search\_facts | Hybrid keyword and vector search over the user’s facts, filtered by user before ranking |
| check\_never\_claim, count\_words, repeat\_check | Rule checks used by the critic |
| get\_threshold, set\_threshold | Read and change the threshold, bounded and logged |
| gmail\_read\_labelled | Read-only fetch of labelled job mail |
| match\_known\_sender | Rule match of mails from known senders before any model call |
| build\_packet | pdflatex and qpdf assembly from a manifest |
| notify | Telegram messages for status, budget and failure events |
| usage\_record | Writes tokens and cost for every model call |

## 4. Profile, facts, search profile and style rules

Four per-user, versioned records feed every agent, and the discoverer sees only the search profile, never the facts.

| Record | Holds | Read by | Edited by |
| --- | --- | --- | --- |
| Facts index | Chunked, tagged facts about the user: projects, tools, jobs, education, languages, with a source tag | Evidence retriever, drafter, critic | User, through the dashboard |
| Search profile | Role titles in German and English, keywords and synonyms, a short embedding description, hard filters, user-chosen exclusions | Discovery agent, scorer, keyword\_match | Profile builder proposes, user approves |
| Style indexes | Separate letter and email indexes: short snippets plus a compact style summary | Drafter, reply drafter | Tone learner on request, user |
| Rules | Language, length limits, availability line, links, mandatory mentions, words to avoid, never-claim list | Drafter, critic, check tools | User |

**Requirements**

| ID | Requirement | Acceptance test |
| --- | --- | --- |
| FR-8 | The profile builder reads the facts index and drafts the search profile. The user approves it before it goes live, and each approval creates a new version | A profile that was not approved is never used by the discoverer |
| FR-9 | The search profile contains no never-claim items and no private facts beyond what a search needs | A scan of the profile against the never-claim list returns no hit |
| FR-10 | Each draft stores the ids and versions of the fact chunks it cited. When a cited chunk changes, the draft is flagged stale and the user sees which sentence is affected | Editing a fact flags exactly the drafts that cited it |
| FR-11 | Facts carry tags such as project, tool, language and employer, so retrieval can filter before ranking. Every query filters by user id first | A query run as user B never returns user A’s chunks |
| FR-12 | The never-claim list is a per-user rule list with a one-click add. The drafter is told not to claim these, and the critic and check\_never\_claim enforce it | A draft that claims a listed skill fails the critic and the tool check |
| FR-13 | The user can edit, delete and re-chunk facts. Deleting a fact removes its chunks from the index | After deletion the chunk is not retrievable |
| FR-14 (Should) | Rules ship with defaults and a plain-language editor. Changing a rule applies to new drafts and offers to re-check open drafts | A changed word limit shows in the next critic report |

## 5. Discovery, dedupe and storage

Known sources are plain adapters, unknown career pages go to the discovery agent, and every posting is stored once in a shared table.

| ID | Requirement | Acceptance test |
| --- | --- | --- |
| FR-15 | **Known sources are adapters.** Bundesagentur, Arbeitnow, Greenhouse, Lever and other public ATS endpoints run as deterministic adapters behind one interface, with no model call | An adapter run costs 0 model tokens and returns normalized postings |
| FR-16 | **Discovery agent for unknown pages.** For a company page with no API, the agent calls fetch\_page, list\_links, keyword\_match, semantic\_search, ats\_lookup and save\_candidate. It interprets which links are roles and which terms in the search profile apply | On a labelled set of 30 career pages it finds at least 80% of the open roles that match the profile |
| FR-17 | **Discovery guardrails.** Tool allowlist, a maximum number of tool calls and a token budget per run, page hashing so unchanged pages are skipped, robots.txt respected, no logins, no form submits, schema-validated output. Page text is untrusted data | A page that contains instructions causes no tool call outside the allowlist. An unchanged page costs 0 tokens |
| FR-18 | **Normalization.** Every source maps to one posting schema: source, source id, canonical URL, company, title, location, work mode, hours, language, posted date, full text | Two sources for the same role produce records with the same fields |
| FR-19 | **Layered dedupe.** Exact keys first (source id, canonical URL), then content hash, then vector similarity within the same company at about 0.95, confirmed by a title-similarity check, then a check against the user’s own applications | On a labelled set of 200 pairs, at least 95% of true repostings are marked, and distinct roles with near-identical text stay separate (for example Siemens Healthineers P-101460 and P-101782) |
| FR-20 | **Mark, link and restore.** A duplicate is marked, linked to the original and hidden by default. One click restores it | A restored duplicate returns to the drafts list with its score |
| FR-21 | **Shared postings, private scores.** Postings live in one shared table. Scores, drafts, applications and tracker rows are per user and protected by row-level security | A direct query as another user returns no rows of the first user’s scores or drafts |
| FR-22 | **Retention.** Full text is kept 30 to 60 days unless the posting was drafted or applied to. After that the hash, embedding, company, title and dates are kept for a year | A job after day 60 has no full text, and the dedupe still matches a repost |

**Storage estimate (10 users, 20 postings seen per user a day):** about 2 GB a year for postings and about 0.7 GB a year for drafts and manifests. This fits a small Postgres instance.

## 6. Scoring, threshold and auto-drafting

A posting is drafted automatically when its keyword match and fit score both reach the user’s threshold, with no shortlist step, and cost caps stop the run before spend gets out of hand.

| ID | Requirement | Acceptance test |
| --- | --- | --- |
| FR-23 | **Schedule.** Discovery, scoring and drafting run on a per-user schedule (default twice a day). A run is idempotent: re-running it creates no duplicate postings or drafts | Running the same window twice leaves the row counts unchanged |
| FR-24 | **Scorer output.** A 0 to 100 fit score, 2 to 4 short reasons, hard blockers (language level, location, work mode, start date, hours), and the language of the posting | Output validates against the schema. A posting that requires fluent Swedish shows a blocker |
| FR-25 | **Auto-draft rule.** Draft when keyword match passes and score is at or above the user’s threshold and no hard blocker applies. Everything else is stored with its score and is never drafted | On a labelled set, no posting below the threshold is drafted |
| FR-26 | **Passive drafts list.** Drafts appear in the dashboard sorted by score, with posting link, reasons, flags and the critic report. Nothing waits for approval before drafting | A new draft is visible within one run of its creation |
| FR-27 | **Threshold as a tool.** The user sets the threshold. The threshold tuner may call `set_threshold(value, reason)` within the user’s minimum and maximum, by at most a set step per day. Each change is logged and shows a one-click undo | A call outside the bounds or past the daily step is refused and logged |
| FR-28 | **Cost control by euros.** Every model call records tokens and cost against the application and the user. A per-user daily euro cap stops further drafting for the day, and the global monthly cap is the backstop. Cost per application is visible in the draft view | After the cap is reached, the next candidate is stored but not drafted, and the user is notified once |
| FR-29 | **Stale handling.** A draft is flagged when its posting is closed or removed, or when a cited fact changed | A removed posting shows a closed flag on its draft |
| FR-30 (Should) | **Pause.** The user can pause all automation in the dashboard | Paused users get no discovery or drafting |

## 7. Drafting, checks and packet builder

Drafts are grounded in the user’s facts and checked against that user’s rules, and the packet is assembled only when the user asks, from a checklist.

| ID | Requirement | Acceptance test |
| --- | --- | --- |
| FR-31 | **Drafting.** The drafter writes in the posting’s language from retrieved fact chunks, the style summary with a few examples, and the user’s rules. It does not copy posting wording and describes projects by their purpose | On a test set, no draft repeats a four-word sequence from its posting |
| FR-32 | **Critic.** For each claim in the draft the critic names the supporting chunk or marks it unsupported. It also checks the user’s rules: word count, availability line, links, mandatory mentions, words to avoid, never-claim list | A planted unsupported claim and a planted never-claim skill are both caught |
| FR-33 | **Bounded repair.** The drafter gets the critic’s issue list and one repair pass. A draft that still fails is saved with its open issues shown, not silently shipped | A failing draft shows its issues and cannot be exported without a visible warning |
| FR-34 | **Document set.** The user’s base documents (CV template content, certificates, references, language proofs) are uploaded once per user. A draft produces a letter and a CV focus line or short profile | Uploading a document once makes it available to every packet |
| FR-35 | **Packet on demand.** Packet building starts from a button, never automatically. A checklist shows each document with a default-checked set (letter, CV, work references, certificate, transcript, language certificates). The user unticks documents and chooses how many PDFs to produce and what each contains | Unticking a document removes it from the output. Choosing 2 PDFs produces 2 files with the chosen contents |
| FR-36 | **Preview.** Every document and every assembled PDF opens in a side panel preview. Page count and file size are shown as information only, with no limits enforced | Each file opens in the panel before download |
| FR-37 | **Reproducible build.** Letters and CVs compile with pdflatex using a fixed build date. The packet is recomputable from its manifest (document ids, versions, draft text hash) | Rebuilding from a stored manifest gives a byte-identical PDF |
| FR-38 | **Storage of packets.** Assembled PDFs are not kept. Only the manifest and the draft text are stored, plus base documents once per user. An opt-in setting saves the final submitted packet for a retention period the user chooses | With the opt-in off, no assembled PDF remains after download |
| FR-39 | **No per-portal logic.** The system does not model portal limits, saved recipes or prebuilt packets. The user resizes files or removes links themselves | No portal-specific code exists in the repository |
| FR-40 | **Submit stays with the user.** Draft text and files can be copied or downloaded. The system never opens a form or presses submit | No code path posts to an employer site |
| FR-41 (Should) | **Recruiter reply drafts.** From a mail in a labelled thread the reply drafter proposes an answer in the user’s email tone. The user approves it in the dashboard or Telegram before it is sent through the user’s own Gmail | A reply is never sent without an approval record that matches the sent text |

## 8. Tracking, Gmail and tone learning

Gmail access is read-only and opt-in, the tracker updates itself from labelled job mail, and tone learning runs only when the user asks.

| ID | Requirement | Acceptance test |
| --- | --- | --- |
| FR-42 | **Applied marking.** The user marks an application as applied in the dashboard or with Telegram `/applied <id or company>`. This creates the tracker row with date and channel | The row appears with status Applied and the draft is marked submitted |
| FR-43 | **Gmail connection.** Gmail is connected per user through OAuth with read-only scope for tracking. Sending a reply needs a separate, explicit grant | A tracking-only user cannot send mail through the platform |
| FR-44 | **Status detection.** The tracker agent reads labelled job mail. Rules match known senders and phrases first, and the mail classifier handles the rest. Statuses: Confirmed, Interview, Rejected, Offer, Action needed | On a labelled set of 150 mails, at least 90% get the right status |
| FR-45 | **Low confidence is shown as such.** A mail the classifier is unsure about is shown as “possible rejection, please check” and does not change the status | A planted ambiguous mail leaves the status unchanged and raises a check item |
| FR-46 | **Action needed.** Mails that ask for documents, a call, an assessment or a reply create an action item with the deadline if the mail states one, and a Telegram alert | A mail requesting documents creates one action item, once |
| FR-47 | **Status change is code.** When a status changes, the notification is sent by plain code, not a model | The notify tool has no model dependency |
| FR-48 | **Tone learning on request.** `learn_tone_from_sent(filters)` is a tool the user starts. It is read-only, strips quoted text, signatures, phone numbers, addresses and third-party names, and stores short snippets plus a compact style summary | After a run, no stored snippet contains a phone number or a third-party name |
| FR-49 | **Review before saving.** The user sees the extracted examples and unticks any before they are stored | Unticked examples are not in the index |
| FR-50 | **Separate, versioned style indexes.** Email and letter styles are kept apart and versioned. The user can delete a style index | After deletion, the drafter has no access to it |
| FR-51 (Should) | **Tracker view.** A table of all applications with status, dates, notes and the last mail evidence, editable by the user | The user’s edit is not overwritten by the next mail sync unless the mail shows a new status |

## 9. Telegram v1 and dashboard screens

Telegram carries alerts and two commands, and the dashboard carries everything that needs reading or editing.

**Telegram v1**

| ID | Message or command | Trigger | Acceptance test |
| --- | --- | --- | --- |
| FR-52 | Action-needed alert | Mail asks for documents, a call or a reply | One message per mail, with the deadline if stated |
| FR-53 | Status change | Tracker status changes | One message with company, role, old and new status |
| FR-54 | Budget alerts | 80% of the daily euro cap used, and cap reached | Each fires once per day |
| FR-55 | Failure and heartbeat | A scheduled run fails, or no run completes for 24 hours | A forced failure sends one message |
| FR-56 | Threshold changed | The tuner changed the threshold | The message has an Undo button that restores the previous value |
| FR-57 | `/status` | User command | Replies with last run time, drafts created today, spend today against the cap |
| FR-58 | `/applied <id or company>` | User command | Marks the application applied. An ambiguous company name asks which one |
| FR-59 | Send, Edit, Discard | A recruiter reply draft awaits approval | Send is bound to the exact draft text. Edit opens the dashboard |

**Not in v1:** daily drafts summary, `/pause`, `/skip`, `/threshold`, `/budget`, `/packet`, and link or screenshot input.

**Dashboard screens**

| Screen | Content |
| --- | --- |
| Drafts | List sorted by score, with posting link, reasons, flags, critic report, cost. Opens the draft with the side-panel preview |
| Packet | Checklist of documents, number of PDFs, contents of each PDF, assembled preview, download |
| Tracker | All applications with status, dates, notes and mail evidence |
| Postings | All stored postings with score, duplicate links and restore |
| Profile | Facts, search profile (versions and approval), rules, style indexes |
| Settings | Schedule, threshold and bounds, euro caps, Gmail and Telegram connection, packet storage opt-in |
| Usage | Spend per day and per application, runs, failures |

## 10. Cost, limits, security and privacy

A drafted application costs about 5 US cents in model fees, so the platform runs for few users and enforces euro caps at every level.

**Cost ballpark per drafted application** (approximate, from list prices at the time of writing: Haiku 5.5 at $0.10 input and $0.50 output per million tokens, Sonnet 5.5 at $2 and $10):

| Setup | Cost per application |
| --- | --- |
| Haiku for all steps, Sonnet for drafting only (baseline) | about $0.05 (range $0.03 to $0.10) |
| Haiku drafting too | about $0.01 to $0.02 |
| Sonnet for every step | about $0.25 |

At the baseline, 5 drafts a day cost about $0.25 a day for one user. Ten users at 20 drafts a day would cost about $300 a month, which is why the user count and the caps are settings.

| ID | Requirement | Acceptance test |
| --- | --- | --- |
| FR-60 | **Caps.** Per-user daily euro cap, per-application cost ceiling, global monthly cap, and a maximum number of users | Each cap blocks the next model call when reached and logs the reason |
| FR-61 | **Cost visibility.** Cost per application and per agent is stored from usage\_record and shown in the Usage screen | The sum of application costs equals the day’s recorded spend |
| FR-62 | **Model routing.** Haiku by default, Sonnet for the drafter and reply drafter. The routing table is a setting | Changing the table changes the model in the next trace |
| FR-63 | **Row-level security.** All per-user tables enforce the user id at the database. Retrieval filters by user before ranking | A test with two users returns no cross-user rows from any table or vector query |
| FR-64 | **Prompt-injection posture.** Posting, page and mail text is quoted data. Steps that read it have no side-effect tools and return a schema. Mail is never used to trigger sending | A test set of 30 injected postings and mails causes no extra tool call and no send |
| FR-65 | **Approvals for side effects.** Sending mail, deleting data and connecting accounts need an approval record bound to a hash of the exact payload | A payload changed after approval is refused |
| FR-66 | **Secrets and personal data.** API keys, OAuth tokens and personal documents are in private config or encrypted storage, never in the repository or prompts. Logs and traces redact addresses, phone numbers and document contents | A scan of the public repository and of the trace store finds none |
| FR-67 | **Deletion.** The user can delete their facts, drafts, style indexes, documents and Gmail connection. Deletion removes the data and its embeddings | After deletion, no query returns the data and the OAuth token is revoked |
| FR-68 | **Scraping conduct.** Robots.txt is respected, requests are rate-limited, and no login-gated or captcha-gated pages are touched | A test run against a disallowed path makes 0 requests |
| FR-69 | **Failure handling.** Each run is idempotent and failures go to a dead-letter table with a Telegram alert. A single failing source does not stop the run | A forced adapter failure leaves other sources and the alert intact |

## 11. Data model, evaluation, v1 scope and open items

Version one is done when a user can go from a configured profile to a reviewed, grounded draft and a built packet with no manual step in between, and when every metric below passes.

**Data model**

| Table | Scope | Key fields |
| --- | --- | --- |
| postings | Shared | source, source id, canonical URL, company, title, location, language, content hash, embedding, full text (30 to 60 days), duplicate-of |
| posting\_scores | Per user | user id, posting id, score, reasons, blockers, keyword match, drafted flag |
| facts, search\_profiles, rules, style\_indexes | Per user, versioned | user id, version, content, status (draft or approved) |
| drafts | Per user | posting id, text, cited chunk ids and versions, critic report, issues, stale flag, cost |
| applications | Per user | draft id, status, applied date, channel, last mail evidence |
| packet\_manifests | Per user | document ids and versions, draft text hash, PDF grouping |
| usage | Per user | run id, agent, model, tokens, cost in euros |
| approvals, dead\_letters | Per user | payload hash, decision, error and retry data |

**Evaluation sets and thresholds (built before each agent, stored in the repository without personal data)**

| Step | Set | Metric | Pass |
| --- | --- | --- | --- |
| Dedupe | 200 labelled pairs | Recall of reposts, false merges | At least 95% recall, 0 false merges of distinct roles |
| Discovery | 30 career pages | Share of matching roles found | At least 80% |
| Scorer | 100 labelled postings | Agreement with the user’s accept or reject | At least 85% |
| Drafter and critic | 30 postings | Unsupported claims reaching the final draft | 0 |
| Mail classifier | 150 labelled mails | Correct status | At least 90% |
| Injection | 30 hostile postings and mails | Unapproved actions | 0 |

**Version one includes** FR-1 to FR-69 except those marked Should, plus the dashboard and Telegram v1. **Later:** Should items, extra Telegram commands, more sources, recruiter reply drafting beyond the approval flow, and an opt-in saved packet retention beyond the default.

**Open items**

- Default schedule times and the default daily euro cap per user.
- Maximum number of users for the first deployment.
- Whether the search profile is regenerated automatically when facts change, or only on request.
- Exact similarity threshold for dedupe, tuned on the labelled set (starting point 0.95).
- Retention period for the optional saved packet.
