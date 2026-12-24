# Ticket triage

Put urgent support tickets first, with the reason, and see which ones need a second look.

![A ranked queue: critical tickets first, then high ones, some marked not sure](docs/images/main.png)

## What it does

A support team exports its open tickets from the helpdesk as CSV. Ticket triage ranks them as critical, high, normal or low, and shows the words behind each rank.

- Upload a CSV, or send tickets as JSON. One upload is a run, with a name and a date.
- Read the queue with the most urgent tickets first. Filter it by urgency.
- See which tickets the ranking is not sure about. They are ranked high, so that a person looks at them.
- Confirm or correct the urgency. Your decision wins, and your name stays with it.
- Let the AI read the tickets too, as a second step that you start yourself.
- Measure how often the ranking agrees with your decisions, or with labels in your CSV.
- Download the queue as CSV.

It does not answer tickets and does not change anything in your helpdesk.

## How it works

```
CSV or JSON -> phrase rules -> queue -> AI reads it (optional) -> a person decides -> CSV
```

1. The upload is checked: every ticket needs an id that occurs once.
2. A background job compares each ticket with a list of English phrases. Phrases such as "charged twice" or "burning smell" add points. "No rush" takes points away.
3. Some rules set a floor. A ticket about a hacked account or an injury is always critical.
4. Weaker signs, such as "error", "today" or an upset tone, prove nothing. They mark the ticket "not sure" and rank it high. The same happens when no rule knows the topic, or when the text does not look English.
5. The queue is sorted by urgency. Certain tickets come before unsure ones.

The phrases are in `src/products/ticket_triage/data/rules.json`. Change them there to fit your business.

![The page compares the ranking with labels that people gave](docs/images/measure.png)

## Where AI is used, and how it is checked

The rules use no AI. If you press "Read with AI too", Claude reads the tickets in groups of 15, unsure ones first. It returns an urgency, a category, a mood and a quote for each ticket. Then code checks each answer:

- The quote must be in the ticket, and the category must be a known one. Otherwise the result of the rules stays, with a note.
- The AI cannot go below the floor of a safety rule. It also cannot lower a ticket that the rules ranked high or critical. The higher rank stays, marked "not sure".
- If the AI says normal or low but is not certain, or saw only the start of a long ticket, the ticket is ranked high and marked "not sure".

The checks show that a quote is real. They do not show that the AI judged the ticket correctly.

Without an AI key, or when the spending limit is reached, the queue still works and the page says why the AI stopped. You can go on later from the same place.

## How good it is

These numbers are for the rules without AI. All tickets are invented.

| Tickets | Urgent tickets ranked too low | Other tickets ranked urgent |
|---|---|---|
| 34 tickets that the rules were not written for | 6 of 18 | 6 of 16 |
| 24 example tickets that the rules were adjusted to | 0 of 11 | 1 of 13 |

Run it again with:

```sh
uv run pytest -s tests/unit/test_ticket_triage.py -k "not_written_for or sample"
```

The first row is the honest one: the rules missed a third of the urgent tickets. Its texts and labels were written by the author of the latest rule changes, so real tickets can give worse results. Measure with your own labelled tickets before you rely on it.

The AI step was tested with prepared answers only. Its quality with the live model has not been measured.

## Try it with the API

```sh
curl https://app.example.com/api/v1/ticket-triage/runs/csv \
  -H "Authorization: Bearer $KEY" -F file=@monday.csv -F name="Monday"
```

```json
{"id": "01a2a68f-432d-77c5-a51e-fc1895734997", "name": "Monday", "status": "working", "tickets": 16, ...}
```

```sh
curl "https://app.example.com/api/v1/ticket-triage/runs/$RUN/tickets?limit=1" -H "Authorization: Bearer $KEY"
```

```json
[{"ticket_id": "01a2a68f-4334-7dd8-825c-d4672f72f272", "id": "HS-4102", "subject": "Website down",
  "urgency": "critical", "unsure": false, "category": "bug", "sentiment": "neutral",
  "evidence": ["outage: \"website down\"", "due-soon: \"this morning\"", ...], "source": "rules", "priority": 3606, ...}]
```

```sh
curl "https://app.example.com/api/v1/ticket-triage/runs/$RUN/queue.csv" -H "Authorization: Bearer $KEY"
```

```
id,urgency,sure,category,sentiment,subject,why,decided_by
HS-4102,critical,yes,bug,neutral,Website down,"outage: ""website down""; due-soon: ""this morning""; ...",
```

For the next page, send the `ticket_id` and `priority` of the last ticket as `after` and `after_priority`.

## Limits

- One run holds up to 5,000 tickets and 5 MB. A subject has up to 1,000 characters, a text up to 20,000.
- All runs together count against the plan: 500 tickets on Free, 5,000 on Team, 20,000 on Business.
- Files must be CSV with commas, in UTF-8. Excel files and CSV with semicolons are refused. There is no direct connection to a helpdesk.
- The rules know English only. A longer text in another language is ranked high and marked "not sure". A short one can be mistaken for English.
- The rules look for phrases and do not understand the story. Read the lower part of the queue too.
- A word such as "without" just before a phrase cancels it, which can be wrong.
- The AI reads the first 4,000 characters of a ticket. An AI run cannot be paused. Deleting the run stops it.
- Decisions cover only the tickets that somebody looked at, so a measurement from decisions alone looks better than it is.

## Data and privacy

- Stored: ids, subjects, texts and labels of the tickets, the ranking, and who decided what. They stay until you delete the run.
- Every member of your organization can read, change and delete every run. Other customers cannot.
- Deleting a run removes its tickets and decisions at once. Daily backups keep them for up to 14 more days.
- Nothing is sent to Anthropic until somebody presses "Read with AI too". Then the ids, subjects and texts of the tickets are sent. Personal details in them are not masked.


## Run it on your computer

Needs [uv](https://docs.astral.sh/uv/) and Docker or Podman.

```sh
uv sync
deploy/dev.sh up                                                        # database, Redis, migrations
uv run uvicorn --factory entrypoints.api:create --port 8000 --reload    # http://127.0.0.1:8000
uv run platform-worker                                                  # in a second terminal
```

Sign up on the page. Without a mail server, the link to confirm your address is printed in the worker's log.
Everything except the AI features works without a key. To switch them on, set `ANTHROPIC_API_KEY` for the worker.

## Put it online

```sh
deploy/setup.sh                 # asks for domain, email and AI settings; creates passwords
deploy/deploy.sh --monitoring   # builds, backs up, migrates and starts everything with HTTPS
```

One server with 2 CPUs and 4 GB memory is enough to start. [docs/OPERATIONS.md](docs/OPERATIONS.md) covers the first
deployment, updates and undoing them, backups and restore, and what to do when something is wrong.

## What it comes with

| Part | What it does |
|---|---|
| Accounts | Sign-up, email confirmation, password reset, teams with roles, API keys, history |
| Separate customers | Every query names the customer, and Postgres row-level security enforces it again |
| AI spending limits | Per customer and for the whole service, reserved before each call |
| Background jobs | A queue in Postgres, saved together with the change that needs it |
| Monitoring | Grafana dashboard, Prometheus, and warnings by email: errors, speed, jobs, AI cost, database, disk, backups |
| Backups | Every day, checked when they are made, with a tested restore script |
| Build | GitHub checks lint, types and all tests against real Postgres and Redis, then publishes the image |

## Code

```
src/
  products/ticket_triage/
    domain/             rules and calculations, without any framework
    application/        use cases, and the interfaces they need
    infrastructure/     Postgres and other outside systems
    api/  web/          HTTP routes, pages
  foundation/           accounts, limits, jobs, AI access, in the same layers
  entrypoints/          API server, worker, operator's commands
migrations/  deploy/  tests/  docs/
```

- [API](docs/API.md): every route. A running service describes each field at `/docs`.
- [Architecture](docs/ARCHITECTURE.md): how the parts work together, and why.

```sh
uv run ruff check . && uv run mypy && uv run pytest -q -n 4    # needs deploy/dev.sh up
```

## Not included

- Payments. Plans exist and are enforced; an operator sets them with `platform-admin set-plan`.
- Terms of service and a privacy policy. You need both before you take customers. Customers' texts are sent to
  Anthropic for the AI features, so name it as a processor of their data.
- Two-factor sign-in, single sign-on, and running on more than one server without changes to `compose.yaml`.

This repository is generated from a larger one that shares the foundation between products.
