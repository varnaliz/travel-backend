"""Load the seed data. Safe to run again: it does nothing if the data is already there.

Run with: python -m app.seed
"""

import asyncio
import json
import random
from datetime import UTC, date, datetime, timedelta

from argon2 import PasswordHasher
from sqlalchemy import text

from app.db import engine
from app.seed_data import (
    CATEGORIES,
    GETAWAYS,
    OTHER_DESTINATIONS,
    PROVIDERS,
    SCREEN_PACKAGES,
    TERMS,
)

GENERATED_PACKAGES = 5000
SCREEN_PRICE_FILS = 100_00  # AED 100

# Departures 1 to 6 have exactly 10 seats at AED 100. Their ids are listed in the
# README, so they must not change. Each entry is (package id, days from today).
TEN_SEAT_DEPARTURES = [(1, 30), (1, 60), (1, 90), (2, 30), (2, 60), (2, 90)]

TITLES = [
    "{city} Escape",
    "Discover {city}",
    "Highlights of {city}",
    "{city} City Break",
    "Hidden Gems of {city}",
    "A Taste of {city}",
    "{city} in Style",
    "Weekend in {city}",
]


def slug(value):
    return value.lower().replace(" ", "-")


def image(kind, name, number=1):
    return f"https://images.example.com/{kind}/{slug(name)}-{number}.jpg"


def standard_details(city, days, nights):
    """Package contents for packages whose details are not shown on the screens."""
    program = []
    for day in range(1, days + 1):
        if day == 1:
            title, activities = f"Arrival in {city}", ["Transfer to hotel", "Evening at leisure"]
        elif day == days:
            title, activities = "Departure", ["Breakfast", "Transfer to the airport"]
        else:
            title, activities = f"Exploring {city}", ["Guided city walk", "Free afternoon"]
        program.append({"day": day, "title": title, "activities": activities})
    hotel = {"nights": nights, "hotel": f"{city} Central Hotel", "room": "Deluxe Room"}
    return {
        "flights": [f"Round-trip from Dubai to {city}"],
        "transportation": "Airport transfers",
        "accommodation": [hotel] if nights else [],
        "meals": "Daily breakfast",
        "program": program,
    }


def next_occurrence(month, day, today):
    this_year = date(today.year, month, day)
    return this_year if this_year > today else date(today.year + 1, month, day)


def build_destinations():
    rows = []
    for rank, (city, country, code, _) in enumerate(GETAWAYS, start=1):
        rows.append({"city": city, "country": country, "code": code, "rank": rank})
    for code, country, cities in OTHER_DESTINATIONS:
        for city in cities:
            rows.append({"city": city, "country": country, "code": code, "rank": None})
    for number, row in enumerate(rows, start=1):
        row["id"] = number
        row["image"] = image("destinations", row["city"])
    return rows


def package_row(package_id, title, destination, provider_id, days, nights, price_fils, **extra):
    return {
        "id": package_id,
        "title": title,
        "destination_id": destination["id"],
        "provider_id": provider_id,
        "overview": f"{days} days in {destination['city']}, {destination['country']}.",
        "price_fils": price_fils,
        "days": days,
        "nights": nights,
        "event_date": None,
        "images": json.dumps([image("packages", title, n) for n in (1, 2, 3)]),
        "details": json.dumps(standard_details(destination["city"], days, nights)),
        "terms": TERMS,
        "featured_rank": None,
        "top_rank": None,
        "trending_rank": None,
        **extra,
    }


def build_catalogue(destinations, today):
    """Return rows for packages, package_categories and departures."""
    rng = random.Random(50)  # fixed seed, so every install gets the same catalogue
    by_city = {row["city"]: row for row in destinations}
    provider_ids = {name: number for number, (name, _) in enumerate(PROVIDERS, start=1)}
    category_ids = {name: number for number, name in enumerate(CATEGORIES, start=1)}
    packages, links, departures = [], [], []

    def add_departure(package_id, start_date, seats):
        departures.append(
            {
                "id": len(departures) + 1,
                "package_id": package_id,
                "start_date": start_date,
                "seats": seats,
            }
        )

    # Packages shown on the screens: ids 1 to 3.
    for package_id, item in enumerate(SCREEN_PACKAGES, start=1):
        extra = {
            key: item[key] for key in ("overview", "featured_rank", "top_rank", "trending_rank")
        }
        if "details" in item:
            extra["details"] = json.dumps(item["details"])
        if "event_month_day" in item:
            extra["event_date"] = next_occurrence(*item["event_month_day"], today)
        packages.append(
            package_row(
                package_id,
                item["title"],
                by_city[item["city"]],
                provider_ids[item["provider"]],
                item["days"],
                item["nights"],
                SCREEN_PRICE_FILS,
                **extra,
            )
        )
        for name in item["categories"]:
            links.append({"package_id": package_id, "category_id": category_ids[name]})

    # The 10-seat departures come first, so they get ids 1 to 6.
    for package_id, days_ahead in TEN_SEAT_DEPARTURES:
        add_departure(package_id, today + timedelta(days=days_ahead), 10)
    for package in packages:
        if package["event_date"]:
            add_departure(package["id"], package["event_date"], 40)

    # Generated packages. Getaways get a fixed number; the rest are spread evenly.
    targets = [by_city[city] for city, _, _, count in GETAWAYS for _ in range(count)]
    others = [row for row in destinations if row["rank"] is None]
    while len(targets) < GENERATED_PACKAGES:
        targets.append(others[len(targets) % len(others)])
    for number, destination in enumerate(targets):
        package_id = len(packages) + 1
        days = rng.randint(3, 10)
        packages.append(
            package_row(
                package_id,
                rng.choice(TITLES).format(city=destination["city"]),
                destination,
                rng.randint(1, len(PROVIDERS)),
                days,
                days - 1,
                rng.randint(5, 150) * 100_00,  # AED 500 to 15,000
            )
        )
        for category_id in rng.sample(list(category_ids.values()), k=rng.randint(1, 2)):
            links.append({"package_id": package_id, "category_id": category_id})
        # 2, 3, 4, 5 or 6 departures: 4 on average, so 20,000 in total.
        for days_ahead in sorted(rng.sample(range(14, 365), k=2 + number % 5)):
            add_departure(package_id, today + timedelta(days=days_ahead), rng.randint(12, 40))

    return packages, links, departures


async def seed(connection):
    # Wait here if another seed is running. Released when the transaction ends.
    await connection.execute(text("SELECT pg_advisory_xact_lock(5000)"))
    if await connection.scalar(text("SELECT count(*) FROM customers")):
        print("Seed data is already loaded, nothing to do.")
        return

    now = datetime.now(UTC)
    destinations = build_destinations()
    packages, links, departures = build_catalogue(destinations, now.date())
    hasher = PasswordHasher()

    async def insert(sql, rows):
        await connection.execute(text(sql), rows)

    await insert(
        """INSERT INTO destinations (id, city, country, country_code, image_url, getaway_rank)
           VALUES (:id, :city, :country, :code, :image, :rank)""",
        destinations,
    )
    await insert(
        """INSERT INTO providers (id, name, avatar_url, rating, verified)
           VALUES (:id, :name, :avatar, :rating, true)""",
        [
            {"id": n, "name": name, "avatar": image("providers", name), "rating": rating}
            for n, (name, rating) in enumerate(PROVIDERS, start=1)
        ],
    )
    await insert(
        "INSERT INTO categories (id, slug, name) VALUES (:id, :slug, :name)",
        [{"id": n, "slug": slug(name), "name": name} for n, name in enumerate(CATEGORIES, start=1)],
    )
    await insert(
        """INSERT INTO packages (id, title, destination_id, provider_id, overview, price_fils,
                                 days, nights, event_date, images, details, terms,
                                 featured_rank, top_rank, trending_rank)
           VALUES (:id, :title, :destination_id, :provider_id, :overview, :price_fils,
                   :days, :nights, :event_date, CAST(:images AS jsonb), CAST(:details AS jsonb),
                   :terms, :featured_rank, :top_rank, :trending_rank)""",
        packages,
    )
    await insert(
        """INSERT INTO package_categories (package_id, category_id)
           VALUES (:package_id, :category_id)""",
        links,
    )
    await insert(
        """INSERT INTO departures (id, package_id, start_date, seats_total, seats_available)
           VALUES (:id, :package_id, :start_date, :seats, :seats)""",
        departures,
    )
    await insert(
        """INSERT INTO customers (id, email, name, password_hash)
           VALUES (:id, :email, :name, :hash)""",
        [
            {
                "id": n,
                "email": f"user{n}@example.com",
                "name": "Hassan" if n == 1 else f"User {n}",
                "hash": hasher.hash("password123"),
            }
            for n in range(1, 21)
        ],
    )
    await insert(
        "INSERT INTO promo_codes (code, percent_off, ends_at) VALUES ('FLASH50', 50, :ends_at)",
        {"ends_at": now + timedelta(hours=45)},
    )

    # We chose the ids above, so move each id counter past the last one used.
    for table in ("destinations", "providers", "categories", "packages", "departures", "customers"):
        await connection.execute(
            text(
                f"""SELECT setval(pg_get_serial_sequence('{table}', 'id'),
                                  (SELECT max(id) FROM {table}))"""
            )
        )
    print(f"Loaded {len(packages)} packages and {len(departures)} departures.")


async def create_admin(connection):
    """Separate from the rest, so that a database seeded earlier gets its admin too."""
    if await connection.scalar(text("SELECT count(*) FROM customers WHERE is_admin")):
        return
    await connection.execute(
        text(
            """INSERT INTO customers (email, name, password_hash, is_admin)
               VALUES ('admin@example.com', 'Admin', :hash, true)
               ON CONFLICT (email) DO NOTHING"""
        ),
        {"hash": PasswordHasher().hash("password123")},
    )


async def main():
    # One transaction: either all the seed data is loaded, or none of it.
    async with engine.begin() as connection:
        await seed(connection)
        await create_admin(connection)
    # Give the query planner fresh row counts straight after the bulk load.
    async with engine.begin() as connection:
        await connection.execute(text("ANALYZE"))
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
