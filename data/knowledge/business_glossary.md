# Business glossary

Each section defines one business term. Always use these exact definitions.

## Reference date (as-of date)
The dataset is frozen at 2025-12-31. Never use CURRENT_DATE or NOW(). Every "last N days", "this year", "currently" or "today" is relative to DATE '2025-12-31'. "Last year" means 2024 and "this year" means 2025.

## Active customer
A customer that has not churned: customers.churn_date IS NULL. Also called a current customer or a live account.

## Churned customer
A customer with customers.churn_date IS NOT NULL. A customer churned in a period when churn_date falls inside that period.

## Net churn rate (monthly customer churn rate)
For a given month, net churn rate = customers lost in the month / customers active at the start of the month, as a percentage rounded to 2 decimals.
- Active at the start of the month: signup_date < first day of the month AND (churn_date IS NULL OR churn_date >= first day of the month).
- Lost in the month: signup_date < first day of the month AND churn_date >= first day of the month AND churn_date < first day of the next month.
Customers that sign up inside the month are excluded from both numbers. There is no expansion or reactivation in this dataset, so net churn equals gross churn.

## MRR (monthly recurring revenue)
The sum of subscriptions.monthly_price over active subscriptions, meaning subscriptions.end_date IS NULL. MRR is a snapshot at the reference date, in USD.

## ARPA (average revenue per account)
ARPA = MRR / number of active customers, in USD, rounded to 2 decimals.

## Active user (engaged customer)
A customer account with at least one product event in the 30 days up to and including the reference date: product_events.event_date > DATE '2025-12-31' - 30 AND product_events.event_date <= DATE '2025-12-31'. Count distinct customer_id. A "user" in this dataset is a customer account.

## Revenue (paid revenue)
Revenue is the sum of invoices.amount for invoices with status = 'paid'. Refunded and failed invoices are not revenue. Revenue for a period uses invoices.invoice_date.

## Refunded amount
The sum of invoices.amount where status = 'refunded'.

## Failed payment
An invoice with status = 'failed'.

## Customer lifetime
For a churned customer, lifetime in months = date_diff('month', signup_date, churn_date). Only churned customers have a lifetime.

## Open ticket
A support ticket with status = 'open'. Priorities from lowest to highest: 'low', 'medium', 'high', 'urgent'. "High priority" means priority = 'high' (urgent is separate unless the question says "high or urgent").
