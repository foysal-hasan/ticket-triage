# API of Ticket triage

Create a key on the account page and send it as `Authorization: Bearer <key>`. Errors have a `code` and a `message` that can be shown to people. A running service describes every field at `/docs`.

| Status | Meaning |
|---|---|
| 202 | Accepted; the result follows in the background |
| 401, 403 | Not signed in, or not allowed |
| 402 | A limit of the plan is reached |
| 404 | Not found, also for things of other customers |
| 409 | Somebody else changed it first |
| 422 | The input cannot be used; the message says why |
| 429 | Too many requests; `Retry-After` says how long to wait |

## Ticket triage

| Route | What it does |
|---|---|
| `POST /api/v1/ticket-triage/runs` | Ranking runs in the background. Read the run until its status is no longer `working`. |
| `GET /api/v1/ticket-triage/runs` | Runs of your organization, newest first. |
| `POST /api/v1/ticket-triage/runs/csv` | UTF-8 CSV with `id` and `subject` or `body`. Optional labels: `urgency`, `category`, `sentiment`. |
| `POST /api/v1/ticket-triage/runs/example` | Invented tickets with labels, to try the product with. |
| `GET /api/v1/ticket-triage/runs/{run_id}` | How far the run is, and how many tickets have each urgency. |
| `DELETE /api/v1/ticket-triage/runs/{run_id}` | Deletes the run, its tickets and the decisions on them. |
| `GET /api/v1/ticket-triage/runs/{run_id}/tickets` | Most urgent first. `unsure=true` shows only tickets that were ranked high because of doubt. |
| `GET /api/v1/ticket-triage/runs/{run_id}/tickets/{ticket_id}` | One ticket with its whole text. |
| `PUT /api/v1/ticket-triage/runs/{run_id}/tickets/{ticket_id}/urgency` | Confirm or correct the urgency. The evaluation then compares the ranking with your decision. |
| `POST /api/v1/ticket-triage/runs/{run_id}/ai` | Sends the tickets to the AI provider, unsure ones first. Read the run until `ai_status` is no longer `working`. |
| `GET /api/v1/ticket-triage/runs/{run_id}/evaluation` | How often the ranking agrees with your decisions and with the labels in your CSV. |
| `GET /api/v1/ticket-triage/runs/{run_id}/queue.csv` | The whole queue as CSV. Text that looks like a spreadsheet formula starts with an apostrophe. |

## Sign in

| Route | What it does |
|---|---|
| `POST /api/v1/auth/register` | Create an account and an organization. Always answers the same, also when the address is known. |
| `POST /api/v1/auth/verify` | Confirm an email address with the token from the message. |
| `POST /api/v1/auth/login` | Sign in and get the session cookie. |
| `POST /api/v1/auth/logout` | End this session. |
| `POST /api/v1/auth/request-reset` | Send a link for a new password, if the account exists. |
| `POST /api/v1/auth/reset` | Choose a new password with the token from the message. Ends every session. |
| `POST /api/v1/auth/accept-invitation` | Join an organization with the token from the invitation. |

## Account

| Route | What it does |
|---|---|
| `GET /api/v1/account/me` | Who is signed in, and for which organization. |
| `GET /api/v1/account/members` | The people in your organization. |
| `POST /api/v1/account/invitations` | Invite somebody by email. Needs the admin role. |
| `DELETE /api/v1/account/members/{user_id}` | Remove somebody from your organization. Needs the admin role. |
| `GET /api/v1/account/api-keys` | Your organization's API keys, without the keys themselves. |
| `POST /api/v1/account/api-keys` | Create a key for your own programs. It is shown only once. |
| `DELETE /api/v1/account/api-keys/{key_id}` | Make a key useless at once. |
| `GET /api/v1/account/ai-usage` | AI cost of your organization this month, and its limit. |
| `GET /api/v1/account/history` | The latest 100 changes to members, keys and plan. |
| `GET /api/v1/products` | The products of this service. |
