# Travel backend

Python, FastAPI and PostgreSQL. See [docs/design.md](docs/design.md) for the design.

## What is where

| Path | Contents |
|---|---|
| `app/` | The API, and the background worker (`worker.py`) |
| `app/booking_service.py` | Booking rules: reserve seats, charge, settle |
| `app/trip_planner.py` | Trip plan rules: call the AI, check the reply, retry |
| `fakes/` | The fake payment and AI providers, run as a separate service |
| `migrations/` | Database tables |
| `tests/` | Automated tests, plus the load and metric checks |

## Start

You need Docker with Docker Compose. Ports 8000 and 5432 must be free.

```
docker compose up --build -d --wait
```

This creates the tables, loads the seed data and starts the API at http://localhost:8000.
Interactive API docs are at http://localhost:8000/docs.

The seed data loads on first start. To delete everything and seed again, run
`docker compose down -v`, then the start command.

## Log in

The seeded customers are `user1@example.com` to `user20@example.com`, all with the password `password123`.
Send `POST /auth/login`, then pass the token as `Authorization: Bearer <accessToken>`.

To create another customer, send `name`, `email` and `password` to `POST /auth/register`, then log in.

The admin is `admin@example.com`, also with the password `password123` (for local use only).
Only an admin can create packages, with `POST /packages`. The names to choose from are in
`GET /destinations`, `GET /providers` and `GET /categories`.

## Search and filter packages

All filters are optional, and a package must match every one that is sent:

```
GET /packages?destination=italy&category=family&minPrice=1000&maxPrice=5000&minDays=4&maxDays=7&sort=priceLow
```

Also available: `minNights`, `maxNights`, `minRating`, `startFrom`, `startTo` and `travellers`.
`sort` is `priceLow`, `priceHigh`, `rating`, `shortest` or `longest`.

## Departures with exactly 10 seats

Departure ids **1, 2, 3, 4, 5 and 6**, all at AED 100 per person.
Ids 1 to 3 belong to package 1 and ids 4 to 6 to package 2.

## Test

```
docker compose run --build --rm tests
```

The tests use a separate database, `travel_test`, and never touch the app's data.

With the app running, check the speed of Home, search and package detail under load
(about one minute):

```
docker compose run --build --rm --no-deps tests python tests/load.py
```

To check metrics M5 to M12 against the running containers:

```
docker compose run --build --rm --no-deps tests python tests/acceptance.py
```

This takes about a minute and a half. It makes real bookings on departures 1 to 5, and leaves
FLASH50 expired and the AI set to `slow`. Run it on a freshly seeded system, and seed again
afterwards.

## Logs

The API and the worker write one JSON object per line.

```
docker compose logs -f api worker                      # watch live
docker compose logs api worker | grep <id>             # Linux and macOS
docker compose logs api worker | Select-String <id>    # Windows PowerShell
```

- Every reply has an `X-Request-ID` header. Search for it to see everything one request did.
- Search for a booking id or trip plan id to follow it from the API to the worker.
- `level` is `error` for a fault in our system, and `warning` for a failed payment, AI call or login.

Passwords, tokens and email addresses are never logged.

## Metrics

`GET /metrics` gives an admin the totals for bookings and AI trip plans. Add `?hours=24` for the
last 24 hours.

## Travel assistant

`POST /assistant` answers questions such as "Find me a family trip under AED 3000". It is an AI
agent built with LangChain, and it searches our own packages. It needs an OpenAI key. Create a
file called `.env` in this folder (Git ignores it), then run `docker compose up --build -d`:

```
OPENAI_API_KEY=your-key
OPENAI_MODEL=gpt-6-luna
```

Without a key, only this endpoint is off: it replies 503. Each question makes one or more paid
calls to OpenAI, and sends OpenAI the question and the packages found. The automated tests use a
scripted AI, so they are free and need no key.

## Test mode

`TEST_MODE` is `true` by default in `docker-compose.yml`, because the reviewers' checks need it.
To turn the `/test` endpoints off, set the environment variable `TEST_MODE=false` before starting.

| Setting | Values |
|---|---|
| `payment` | `ok`, `slow`, `decline`, `charge_then_timeout` |
| `ai` | `ok`, `slow`, `error`, `malformed` |
| `flash50EndsAt` | A UTC time, such as `2027-01-31T12:00:00Z` |

Send any of these to `POST /test/settings`. They stay in place until changed, even after a restart.
`GET /test/calls` lists every successful charge and every AI call.

## What I would do next with more time

1. **Refunds.** If a charge arrives after a booking has already failed, the customer should get the
   money back automatically. This is the main gap in the booking flow.
2. **Payment webhooks,** so the provider tells us the result and we do not have to ask.
3. **Safer logins:** shorter-lived tokens with refresh tokens that can be cancelled, and rate
   limiting on login and trip plans.
4. **Production secrets.** The passwords and token secret in `docker-compose.yml` are for local use
   only, and should come from a secret store.
5. **Assistant:** remember the conversation, limit questions per customer to control cost, and
   prepare a booking that is made only after the customer approves it.
5. **Live charts and alerts** with Prometheus and Grafana, such as an alert when bookings stay
   pending for too long, and a central place to keep and search logs.
6. **Cancelling a booking,** once the rules for refunds and returned seats are agreed.
7. **Arabic content and search.**
