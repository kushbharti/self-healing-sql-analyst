"""Generate the demo warehouse: a small, deterministic B2B SaaS dataset in DuckDB.

Run it with:  python -m sql_analyst.demo_data

The data is synthetic (fake names, `.example` e-mail domains, fictional phone numbers). It is
seeded, so every run produces the same database, which keeps answers and evals reproducible.
The dataset is frozen at AS_OF_DATE.
"""

from __future__ import annotations

import argparse
import random
from datetime import date, timedelta
from pathlib import Path

import duckdb
import pandas as pd

from .config import AS_OF_DATE, Settings

AS_OF = date.fromisoformat(AS_OF_DATE)
FIRST_SIGNUP = date(2023, 1, 1)

COUNTRIES = [
    ("United States", 40), ("United Kingdom", 15), ("Germany", 12),
    ("India", 12), ("Canada", 11), ("Australia", 10),
]
INDUSTRIES = ["Software", "Retail", "Healthcare", "Finance", "Education", "Manufacturing"]
# plan -> (monthly price, share of customers, monthly churn probability, events per active day)
PLANS = {
    "Starter": (49, 50, 0.030, 0.06),
    "Growth": (199, 35, 0.018, 0.15),
    "Enterprise": (999, 15, 0.008, 0.35),
}
EVENT_TYPES = ["login", "dashboard_viewed", "report_created", "export", "invite_sent"]
PRIORITIES = [("low", 40), ("medium", 35), ("high", 18), ("urgent", 7)]
FIRST_NAMES = ["Alex", "Maria", "Chen", "Priya", "Liam", "Sofia", "Noah", "Aisha", "Omar", "Elena",
               "Ravi", "Hannah", "Lucas", "Mei", "Diego", "Fatima", "Jonas", "Ingrid", "Kofi", "Yuki"]
LAST_NAMES = ["Smith", "Garcia", "Wang", "Patel", "Brown", "Rossi", "Kim", "Nguyen", "Muller", "Khan",
              "Silva", "Novak", "Olsen", "Sato", "Dubois", "Haddad", "Lopez", "Evans", "Singh", "Okafor"]
COMPANY_A = ["Blue", "Northern", "Prime", "Apex", "Silver", "Urban", "Nova", "Summit", "Pioneer", "Vertex",
             "Cedar", "Harbor", "Iron", "Lumen", "Orbit", "Quartz", "Redwood", "Stellar", "Tidal", "Union"]
COMPANY_B = ["Analytics", "Logistics", "Systems", "Labs", "Partners", "Works", "Group", "Dynamics",
             "Solutions", "Networks", "Foods", "Health", "Capital", "Learning", "Retail", "Tools"]

SCHEMA_SQL = """
CREATE TABLE customers (
    customer_id  INTEGER PRIMARY KEY,
    company_name VARCHAR NOT NULL,
    contact_name VARCHAR NOT NULL,
    email        VARCHAR NOT NULL,
    phone        VARCHAR,
    country      VARCHAR NOT NULL,
    industry     VARCHAR NOT NULL,
    signup_date  DATE NOT NULL,
    churn_date   DATE
);
CREATE TABLE subscriptions (
    subscription_id INTEGER PRIMARY KEY,
    customer_id     INTEGER NOT NULL REFERENCES customers(customer_id),
    plan            VARCHAR NOT NULL,
    monthly_price   DECIMAL(10,2) NOT NULL,
    start_date      DATE NOT NULL,
    end_date        DATE
);
CREATE TABLE invoices (
    invoice_id   INTEGER PRIMARY KEY,
    customer_id  INTEGER NOT NULL REFERENCES customers(customer_id),
    invoice_date DATE NOT NULL,
    amount       DECIMAL(10,2) NOT NULL,
    status       VARCHAR NOT NULL
);
CREATE TABLE product_events (
    event_id    INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
    event_type  VARCHAR NOT NULL,
    event_date  DATE NOT NULL
);
CREATE TABLE support_tickets (
    ticket_id    INTEGER PRIMARY KEY,
    customer_id  INTEGER NOT NULL REFERENCES customers(customer_id),
    created_date DATE NOT NULL,
    priority     VARCHAR NOT NULL,
    status       VARCHAR NOT NULL
);
"""


def _weighted(rng: random.Random, options: list[tuple[str, int]]) -> str:
    return rng.choices([o[0] for o in options], weights=[o[1] for o in options], k=1)[0]


def _add_months(start: date, months: int) -> date:
    """Add whole months; the day of month is clamped to 28 so every month is valid."""
    index = start.year * 12 + (start.month - 1) + months
    return date(index // 12, index % 12 + 1, min(start.day, 28))


def generate_tables(n_customers: int = 400, seed: int = 42) -> dict[str, pd.DataFrame]:
    rng = random.Random(seed)
    span_days = (date(2025, 11, 30) - FIRST_SIGNUP).days
    customers, subscriptions, invoices, events, tickets = [], [], [], [], []
    used_companies: set[str] = set()
    event_id = ticket_id = invoice_id = 0

    for customer_id in range(1, n_customers + 1):
        # later signups are more likely than earlier ones (a growing business)
        signup = FIRST_SIGNUP + timedelta(days=int(span_days * rng.random() ** 0.7))
        plan = _weighted(rng, [(p, v[1]) for p, v in PLANS.items()])
        price, _, hazard, event_rate = PLANS[plan]

        churn_date = None
        for month in range(1, 120):
            window_start = _add_months(signup, month - 1)
            if window_start > AS_OF:
                break
            if rng.random() < hazard:
                candidate = window_start + timedelta(days=rng.randint(1, 27))
                if candidate <= AS_OF:
                    churn_date = candidate
                break

        company = f"{rng.choice(COMPANY_A)} {rng.choice(COMPANY_B)}"
        while company in used_companies:
            company = f"{rng.choice(COMPANY_A)} {rng.choice(COMPANY_B)} {rng.choice(['Inc', 'Ltd', 'GmbH', 'LLC'])}"
        used_companies.add(company)
        first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
        customers.append((
            customer_id, company, f"{first} {last}",
            f"{first.lower()}.{last.lower()}{customer_id}@{company.split()[0].lower()}.example",
            f"+1-555-{rng.randint(100, 999)}-{rng.randint(1000, 9999)}",
            _weighted(rng, COUNTRIES), rng.choice(INDUSTRIES), signup, churn_date,
        ))
        subscriptions.append((customer_id, customer_id, plan, price, signup, churn_date))

        # monthly invoices from signup until churn (or the reference date)
        last_billable = churn_date or AS_OF
        month = 0
        while True:
            invoice_date = _add_months(signup, month)
            if invoice_date > AS_OF or invoice_date > last_billable:
                break
            invoice_id += 1
            roll = rng.random()
            status = "paid" if roll < 0.94 else ("failed" if roll < 0.98 else "refunded")
            invoices.append((invoice_id, customer_id, invoice_date, price, status))
            month += 1

        # product usage while the customer is active (stops shortly before churn)
        active_end = (churn_date - timedelta(days=3)) if churn_date else AS_OF
        active_days = max((active_end - signup).days, 0)
        for _ in range(int(active_days * event_rate * rng.uniform(0.5, 1.5))):
            event_id += 1
            events.append((event_id, customer_id, rng.choice(EVENT_TYPES),
                           signup + timedelta(days=rng.randint(0, active_days))))

        # support tickets
        for _ in range(rng.choices(range(6), weights=[25, 25, 20, 15, 10, 5], k=1)[0]):
            ticket_id += 1
            created = signup + timedelta(days=rng.randint(0, active_days))
            recent = (AS_OF - created).days <= 45
            status = "open" if rng.random() < (0.5 if recent else 0.05) else "resolved"
            tickets.append((ticket_id, customer_id, created, _weighted(rng, PRIORITIES), status))

    return {
        "customers": pd.DataFrame(customers, columns=[
            "customer_id", "company_name", "contact_name", "email", "phone", "country",
            "industry", "signup_date", "churn_date"]),
        "subscriptions": pd.DataFrame(subscriptions, columns=[
            "subscription_id", "customer_id", "plan", "monthly_price", "start_date", "end_date"]),
        "invoices": pd.DataFrame(invoices, columns=[
            "invoice_id", "customer_id", "invoice_date", "amount", "status"]),
        "product_events": pd.DataFrame(events, columns=[
            "event_id", "customer_id", "event_type", "event_date"]),
        "support_tickets": pd.DataFrame(tickets, columns=[
            "ticket_id", "customer_id", "created_date", "priority", "status"]),
    }


def build_database(db_path: Path | str, n_customers: int = 400, seed: int = 42) -> dict[str, int]:
    """Create (or overwrite) the DuckDB file and return the row count of every table."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    tables = generate_tables(n_customers, seed)
    con = duckdb.connect(str(db_path))
    try:
        con.execute(SCHEMA_SQL)
        for name, frame in tables.items():  # dict order = parent tables first
            con.register("staging", frame)
            con.execute(f"INSERT INTO {name} SELECT * FROM staging")
            con.unregister("staging")
        return {name: con.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0] for name in tables}
    finally:
        con.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Create the demo DuckDB warehouse.")
    parser.add_argument("--db-path", default=None, help="Output file (default: WAREHOUSE_DB_PATH or data/warehouse.duckdb)")
    parser.add_argument("--customers", type=int, default=400)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    path = Path(args.db_path) if args.db_path else Settings.from_env().db_path
    counts = build_database(path, args.customers, args.seed)
    print(f"Created {path}")
    for table, rows in counts.items():
        print(f"  {table:<16}{rows:>8,} rows")


if __name__ == "__main__":
    main()
