# Warehouse schema notes

Each section describes one table. Section titles must match the real table names.

## customers
One row per customer account (a company). Use this table for customer counts, geography, industry, signup and churn questions.
- customer_id: unique customer identifier, primary key.
- company_name: company name.
- contact_name: PERSONAL DATA, never use.
- email: PERSONAL DATA, never use.
- phone: PERSONAL DATA, never use.
- country: full English country name. Real values are 'United States', 'United Kingdom', 'Germany', 'India', 'Canada', 'Australia'. Abbreviations such as 'USA', 'US' or 'UK' do not exist in the data.
- industry: one of 'Software', 'Retail', 'Healthcare', 'Finance', 'Education', 'Manufacturing'.
- signup_date: the date the customer signed up.
- churn_date: the date the customer cancelled. NULL means the customer is still active.
Relationships: customers.customer_id is referenced by subscriptions, invoices, product_events and support_tickets.

## subscriptions
One row per customer (1:1 with customers). Holds the plan and its monthly price. Use this table for plan, MRR and plan-mix questions.
- subscription_id: primary key.
- customer_id: foreign key to customers.customer_id.
- plan: one of 'Starter', 'Growth', 'Enterprise' (capitalised exactly like this).
- monthly_price: price per month in USD (Starter 49, Growth 199, Enterprise 999).
- start_date: subscription start, equal to the customer's signup_date.
- end_date: subscription end, equal to the customer's churn_date. NULL means the subscription is active.
Relationships: subscriptions.customer_id -> customers.customer_id.

## invoices
One row per monthly invoice. Use this table for revenue, refunds and failed payments.
- invoice_id: primary key.
- customer_id: foreign key to customers.customer_id.
- invoice_date: the date the invoice was issued.
- amount: invoice amount in USD.
- status: one of 'paid', 'failed', 'refunded' (lowercase).
Relationships: invoices.customer_id -> customers.customer_id.

## product_events
One row per product usage event (login, dashboard view, ...). Use this table for activity and engagement questions.
- event_id: primary key.
- customer_id: foreign key to customers.customer_id.
- event_type: one of 'login', 'dashboard_viewed', 'report_created', 'export', 'invite_sent'.
- event_date: the date of the event.
Relationships: product_events.customer_id -> customers.customer_id.

## support_tickets
One row per customer support ticket. Use this table for support workload questions.
- ticket_id: primary key.
- customer_id: foreign key to customers.customer_id.
- created_date: the date the ticket was created.
- priority: one of 'low', 'medium', 'high', 'urgent' (lowercase).
- status: one of 'open', 'resolved' (lowercase).
Relationships: support_tickets.customer_id -> customers.customer_id.
