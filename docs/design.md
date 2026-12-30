# Travel backend: design

Status: written on Day 1 and updated to match what was built. M1 to M14 refer to the metrics in the assessment.

**Stack:** Python 3.12, FastAPI, PostgreSQL, Docker Compose.

- **PostgreSQL**, because the hardest requirements (no overselling, one charge per key, one FLASH50 per customer) can be enforced with row locks, unique constraints and transactions.
- **FastAPI**, because most of the work is waiting on a database or a provider, which suits async code. It also validates input and generates API docs.
- **No Redis or message queue.** PostgreSQL can hold the pending work, so there is one less service to run and keep consistent.

## Services

| Service | Job |
|---|---|
| `db` | PostgreSQL, with data on a named volume |
| `setup` | Runs migrations and seeding once, then exits. Safe to run again. |
| `api` | Serves the HTTP API, with several worker processes |
| `worker` | Generates trip plans and settles unfinished bookings |
| `fakes` | Fake payment and AI providers, called over HTTP |

The fakes are a separate service, so our timeouts and lost replies are real network behaviour. The fakes keep their settings and call records in their own database schema, so these survive a restart. The app reads them only over HTTP.

AI calls run in `worker`, so a slow AI provider cannot hold up `GET /home` (M11).

## 1. Tables

Conventions:

- Money is a whole number of fils (AED 1 = 100 fils), which avoids rounding errors.
- Times are `timestamptz` in UTC.
- Catalogue ids are integers. Booking and trip plan ids are UUIDs.

### Catalogue

| Table | Main columns | Notes |
|---|---|---|
| `destinations` | `id`, `city`, `country`, `country_code`, `image_url`, `getaway_rank` | At least 100 rows. The rank chooses the "Getaways Panorama" cards. |
| `providers` | `id`, `name`, `avatar_url`, `rating`, `verified` | "Package brought to you by" |
| `categories` | `id`, `slug`, `name` | The "Discover" row |
| `packages` | `id`, `title`, `destination_id`, `provider_id`, `overview`, `price_fils`, `days`, `nights`, `event_date`, `images`, `details`, `terms`, `top_rank`, `trending_rank`, `featured_rank` | Index on `(destination_id, id)`. `event_date` is for packages shown with a date, such as the Coldplay concert. The rank columns choose what Home shows. |
| `package_categories` | `package_id`, `category_id` | Primary key on both |
| `departures` | `id`, `package_id`, `start_date`, `seats_total`, `seats_available` | Index on `(package_id, start_date)`. `CHECK (seats_available BETWEEN 0 AND seats_total)`. |

`packages.details` is JSONB holding flights, transport, accommodation, meals and the daily program. The app always shows it as a whole and never searches inside it, so separate tables would only add joins.

### Customers and bookings

**`customers`**: `id`, `email` (unique, lower case), `name`, `password_hash` (Argon2id), `is_admin`

**`promo_codes`**: `code` (primary key), `percent_off`, `ends_at`

**`bookings`**

| Column | Notes |
|---|---|
| `id` | UUID, also used as the payment reference |
| `customer_id`, `departure_id` | Foreign keys |
| `travellers` | `CHECK (travellers > 0)` |
| `unit_price_fils`, `discount_fils`, `total_fils` | Copied at booking time, so later price changes do not alter old bookings |
| `promo_code` | Null when no code was used |
| `status` | `pending`, `confirmed` or `failed` |
| `failure_reason` | `payment_declined` or `payment_not_completed` |
| `idempotency_key`, `request_hash` | `UNIQUE (customer_id, idempotency_key)` |
| `created_at`, `updated_at` | Partial index on `created_at` where `status = 'pending'` |

**`promo_redemptions`**: `promo_code`, `customer_id`, `booking_id` (unique), `created_at`. The primary key `(promo_code, customer_id)` is what limits FLASH50 to one booking per customer (M9).

**`favourites`**: `customer_id`, `package_id`, `created_at`. Primary key `(customer_id, package_id)`.

**`trip_plans`**

| Column | Notes |
|---|---|
| `id`, `customer_id` | UUID and owner |
| `request` | JSONB: destinations, start date, days, accommodation, notes |
| `status` | `pending`, `ready` or `failed` |
| `plan` | JSONB, set only when `ready` |
| `failure_reason` | Set only when `failed` |
| `attempts` | `CHECK (attempts <= 3)` |
| `next_attempt_at`, `lease_until` | When the worker may pick it up, or pick it up again after a crash |
| `created_at`, `updated_at` | |

## 2. Booking states

```mermaid
stateDiagram-v2
    [*] --> pending: seats and promo reserved
    pending --> confirmed: payment succeeded
    pending --> failed: declined, or no charge found
    confirmed --> [*]
    failed --> [*]
```

`confirmed` and `failed` are final. A pending booking holds its seats.

### Creating a booking

1. **Reserve, in one short transaction:**
   1. Insert the `pending` booking. The unique key lets only one of several identical requests through.
   2. If there is a promo code, check its end time and insert the redemption.
   3. Take the seats:

      ```sql
      UPDATE departures SET seats_available = seats_available - :n
      WHERE id = :id AND seats_available >= :n;
      ```

      If no row changes, roll everything back and return 409. This row is the busiest, so it is locked last and for the shortest time.
2. **Charge, with no transaction open.** Call the provider with the booking id as the reference and a 5-second timeout. Waiting on a provider must not hold locks or a database connection.
3. **Settle, in a second transaction:**
   - Success: set `confirmed`.
   - Declined: set `failed`, return the seats and delete the redemption.
   - No reply: look the charge up by reference. If it succeeded, confirm. If the result is still unknown, leave the booking `pending` and return 202.

Every transaction locks rows in the same order (booking, promo redemption, departure), so two of them cannot deadlock.

Every settlement uses `UPDATE ... WHERE id = :id AND status = 'pending'`. If the request and the worker both try to settle a booking, only one changes the row, so seats cannot be returned twice.

### Repeating a request with the same key

| Existing booking | Reply |
|---|---|
| `pending` | 409 `booking_in_progress` |
| `confirmed` | 200 with the same booking |
| `failed` | 402 again. A new attempt needs a new key. |
| Any, but the request body differs | 422 `idempotency_key_reused` |

A request that was rolled back (sold out or invalid promo) leaves no booking, so its key can be used again.

### Unfinished bookings

Every 5 seconds the worker looks up the charge for bookings that have been pending for more than 10 seconds.

- Charge succeeded: confirm.
- Charge declined: fail and release the seats.
- No charge found: check again until the booking is 30 seconds old, then fail it.
- Provider unreachable: leave it pending and keep trying.

The worker **never sends a charge**, so recovery cannot charge a customer twice.

*Remaining risk:* a charge could reach the provider after we have failed the booking. The 30-second wait makes this unlikely. A real system would also need a refund step.

### Trip plan states

`pending` moves to `ready` or `failed`.

1. `POST /trip-plans` saves a `pending` row and returns 202 at once.
2. The worker claims rows with `FOR UPDATE SKIP LOCKED`, adds 1 to `attempts` and sets a 10-second lease, all **before** calling the AI. A crash therefore still counts as an attempt.
3. Each call times out after 7 seconds. There are at most 3 attempts, with waits of 0.5 and 1 second between them, so the worst case is about 23 seconds.
4. Any plan still pending 25 seconds after creation is failed, including after a restart (M10, M13).
5. The worker handles up to 50 plans at once, so 20 slow plans do not queue behind each other.

Results are saved only if the plan is still `pending` and `attempts` has not changed, so a late result from an old attempt cannot overwrite a newer one.

A failed plan has one of these reasons: `timed_out`, `ai_unavailable` or `invalid_plan`.

A plan is `ready` only if JSON can be extracted from the reply, all required fields are present, and the days are numbered 1 to N with N matching the request.

## 3. Endpoints

All endpoints need `Authorization: Bearer <token>` except `/auth/register`, `/auth/login`, `/health` and `/test/*`. The token is a signed JWT that lasts 24 hours.

| Method and path | Input | Success | Specific errors |
|---|---|---|---|
| `POST /auth/register` | `name`, `email`, `password` (8 or more characters) | 201 with the customer | 409 |
| `POST /auth/login` | `email`, `password` | 200 with token | 401 |
| `GET /home` | | 200 | |
| `GET /packages` | All optional: `destination`, `category`, `minPrice`, `maxPrice`, `minDays`, `maxDays`, `minNights`, `maxNights`, `minRating`, `startFrom`, `startTo`, `travellers`, `sort`, `limit` (default 20, max 50), `cursor` | 200 with `items`, `nextCursor` | 422 |
| `GET /packages/{id}` | | 200 with departures and seats left | 404 |
| `GET /destinations`, `GET /providers`, `GET /categories` | | 200 with every value | |
| `POST /packages` (admins only) | `title`, `city`, `country`, `provider`, `categories`, `overview`, `pricePerPerson`, `days`, `nights`, `images`, `includes?`, `terms`, `departures` | 201 with the package | 403, 422 |
| `GET /favourites` | | 200 | |
| `PUT /favourites/{packageId}` | | 204, also if already saved | 404 |
| `DELETE /favourites/{packageId}` | | 204, also if not saved | |
| `POST /bookings` | `Idempotency-Key` header; `departureId`, `travellers`, `promoCode?` | 201 new, 200 repeat, 202 payment unknown | 400, 402, 404, 409, 422 |
| `GET /bookings` | `limit`, `cursor` | 200 | |
| `GET /bookings/{id}` | | 200 | 404 |
| `POST /trip-plans` | `destinations`, `startDate`, `days` (1 to 30), `accommodation?`, `notes?` | 202 with id | |
| `GET /trip-plans` | `limit`, `cursor` | 200 | |
| `GET /trip-plans/{id}` | | 200 with status and plan | 404 |
| `POST /assistant` | `message` (up to 1,000 characters) | 200 with `answer` | 503 |
| `GET /metrics` (admins only) | `hours?` | 200 with totals | 403 |
| `GET /health` | | 200 | 503 |
| `POST /test/settings` | any of `payment`, `ai`, `flash50EndsAt` | 200 | 404 unless `TEST_MODE=true` |
| `GET /test/calls` | | 200 with charges and AI calls | 404 unless `TEST_MODE=true` |

### Errors

Every error has the same shape. Clients should rely on `code`, not on `message`.

```json
{ "error": { "code": "sold_out", "message": "Not enough seats left on this departure." } }
```

| Status | Codes |
|---|---|
| 400 | `idempotency_key_missing` |
| 401 | `unauthenticated`, `invalid_credentials` |
| 402 | `payment_declined`, `payment_not_completed` |
| 403 | `admin_only` |
| 404 | `not_found` |
| 405 | `method_not_allowed` |
| 409 | `sold_out`, `booking_in_progress`, `email_already_registered` |
| 422 | `validation_error`, `promo_invalid`, `promo_expired`, `promo_already_used`, `departure_closed`, `idempotency_key_reused`, `unknown_destination`, `unknown_provider`, `unknown_category` |
| 500 | `internal_error` |
| 503 | `database_unavailable`, `provider_unavailable` (test endpoints only), `assistant_unavailable` |

**Ownership (M12):** queries for bookings, favourites and trip plans always filter by the customer id from the token. Another customer's record returns 404, not 403, so the reply does not reveal that it exists.

### Keeping reads fast (M2 to M4, M11)

- **`GET /home`**: shared sections are cached in each API process for 30 seconds. The customer's name and the FLASH50 end time are read fresh.
- **`GET /packages?destination=`**: matches city or country in the small `destinations` table, then uses the package index. Other filters are added to the SQL only when they are sent. Paging continues from the last package and does not count skipped rows. With about 5,000 packages the extra filters need no index of their own; a much larger catalogue would.
- **`GET /packages/{id}`**: indexed lookups, not cached, so seats left are current.

Every list reply has `count` (records in this reply) and `totalCount` (all matching records on every page together). The total needs a second query, which is cheap at this size.

Replies show prices in AED (`pricePerPerson: 100.0`, `currency: "AED"`). Whole fils are used only inside the system.

### Travel assistant

`POST /assistant` is an AI agent built with LangChain's `create_agent`. The AI gets the question and two tools, `find_packages` and `get_package_details`. It asks for a tool, our code runs it, and the result goes back to the AI until it can answer.

- **The tools reuse the existing search and detail code**, so the filters and rules are the same as in the API.
- **The AI has little power.** The tools only read packages. It cannot book, pay or read customer data, so a trick question cannot make it do so. The customer id comes from the token, and the AI never sees it.
- **Limits:** 1,000 characters for a question, 20 seconds for an AI call, 45 seconds and 12 steps for an answer. No database connection is held while waiting for the AI.
- **If OpenAI fails or no key is set**, this endpoint replies 503 and everything else keeps working.
- **Logs** record the tools used, tokens and duration, but not the question or answer.

It is separate from the trip planner, which still uses the fake AI provider that the brief asks for.

### Logs

The API and worker write JSON lines to standard output, where Docker collects them.

- **One line for each request** (`request_finished`), with method, path, status, duration, customer id and any error code. Successful health checks are skipped.
- **One line for each business event**, such as `booking_created`, `payment_charge_finished`, `booking_confirmed`, `ai_attempt_finished` and `trip_plan_failed`.
- **A request id** is on every line of a request and in the `X-Request-ID` reply header. The booking id or trip plan id links the API's lines to the worker's.
- **Unexpected errors** are logged once with their full cause, while the customer sees only `internal_error`.
- **Private data stays out:** no passwords, tokens or email addresses. The database library is set to hide query values in its error messages.

### Metrics

`GET /metrics` counts bookings by status, failure reason and value, and trip plans by status, failure reason, number of AI calls and average time to ready. The numbers come from SQL on our own tables, so they are exact, survive restarts and need no extra tools.

The limits: attempts that were never saved, such as sold-out bookings, appear only in the logs, and counting would become slow with millions of rows. For live charts and alerts, Prometheus counters would be the next step.

## 4. What changed while building

- **`event_date` on packages and `getaway_rank` on destinations** were added after a closer look at the screens: the Coldplay card shows a date, and the getaway cards need an order.
- **The fakes got their own database schema**, so their settings and call records survive a restart (M13).
- **The fake payment provider accepts repeated references.** Refusing them would have hidden a double charge in our own code.
- **Late AI results are ignored** by checking `attempts` when saving. A lease alone does not stop a slow worker from overwriting a newer attempt.
- **Registration was added** after the must-haves were finished. The unique email in `customers` prevents duplicate accounts, even if two requests arrive together.
- **Creating packages was added** after the must-haves were finished. An admin panel is out of scope, so this is one endpoint and one `is_admin` column. The admin right is read from the database for each request and not stored in the token, so removing it works at once.
- **Search filters and sorting were added** as a new requirement. They cover the stretch goal "filter by category, price and duration", plus rating, dates and group size.
- **Lists of destinations, providers and categories were added**, because creating a package needs their exact names. They are short, so they are not split into pages.
- **Structured logs and basic metrics were added**, which is one of the stretch goals.
- **A travel assistant was added** with LangChain and OpenAI, at the reviewer's request. The customer waits for the answer, because it usually takes a few seconds. Trip plans stay in the background, because they are retried.

## 5. Assumptions

### Waiting for the reviewer

| # | Question | Assumption until answered |
|---|---|---|
| Q1 | How is the booking key sent, and is it required? | `Idempotency-Key` header, required |
| Q2 | Do Home and package pages need a login? | Yes, because Home greets the customer by name |
| Q3 | Does a booking need traveller names, or only a number? | Only a number |
| Q4 | If payment fails, can the customer use FLASH50 again? | Yes |
| Q5 | If FLASH50 was already used, reject the booking or charge full price? | Reject with 422, so nobody is charged an unexpected amount |
| Q6 | Historical Korea shows 4 nights on one card and 8 on another, and its hotel stays add up to 10. Summer in London shows 5 days and 8 nights. Which are right? | Korea is 5 days and 4 nights, as on its detail page. London and the hotel stays are kept as shown. |
| Q7 | Can customers cancel a confirmed booking? | No, it is not in the brief |

### Our own

- The price belongs to the package, so all its departures cost the same.
- FLASH50's end time is checked when the booking is created, not when payment finishes.
- If a discount does not divide evenly, it is rounded down to a whole fils.
- Departures that start today or earlier, in UAE time, cannot be booked.
- The package page lists only departures that can still be booked, including sold-out ones with 0 seats left.
- A package must match every filter that is sent. `minRating` uses the provider's rating, because packages have none of their own.
- `startFrom`, `startTo` and `travellers` must all be met by the same departure, which must still be open for booking.
- An unknown category or destination gives an empty list, not an error.
- `destination` search ignores case and matches part of a city or country name.
- Payment lookup still works in `charge_then_timeout` mode. Only the charge reply is lost.
- The fake payment provider does not reject a repeated reference. If our code ever charged twice, `GET /test/calls` would show both charges.
- A trip plan has 1 to 10 destinations, and its start date must not be in the past.
- Sending `POST /trip-plans` twice makes two plans. No money is involved, so it has no idempotency key.
- One booking can have at most 100 travellers.
- `GET /test/calls` lists successful charges only, because a declined payment is not a charge.
- "Top" and "Trending" packages are chosen in the seed data, not calculated.
- "London, GP" on the screens is a typo for GB. We store the country as United Kingdom.
- The Coldplay title is cut off on the screen, so we call it "Coldplay Concert". Details that the screens do not show are filled with sample text.
- A new package must use an existing destination, provider and categories. It appears in search at once, but not in the Home sections, because those are chosen in the seed data.
- The brief does not ask for sign-up, but we added `POST /auth/register`. It does not check that the customer owns the email address, because sending messages is out of scope.
