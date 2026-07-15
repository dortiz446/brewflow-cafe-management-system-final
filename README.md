# BrewFlow Café Management System - Deliverable 5 Prototype

A working Flask/SQLite prototype implementing the end-to-end journey: login -> dashboard -> order entry -> kitchen status -> payment/receipt -> inventory/low-stock update -> reporting/audit.

## Run locally

1. Install Python 3.10 or newer.
2. Open a terminal in this folder.
3. Run `pip install -r requirements.txt`.
4. Run `python app.py`.
5. Open `http://127.0.0.1:5000`.

## Demo accounts

All accounts use password `Brew123!`.

* manager - full operational demo
* cashier - order and payment functions
* kitchen - kitchen queue
* inventory - inventory screen
* admin - administrator access
* disabled - disabled-account validation

## Tests

Run `pytest -q`.



\## Deliverable 5 Final Submission



The BrewFlow Deliverable 5 submission includes component design, a pre-prototype User Journey Map, a working café management prototype, functional testing documentation, repository history, and a recorded system demonstration plan.



\## Project Context



BrewFlow Café Management System is a web-based café operations and point-of-sale support system designed for Sunrise Café. The prototype connects authentication, order entry, kitchen preparation, payment processing, inventory management, reporting, and audit tracking.



\## Repository Purpose



This repository preserves the source code, documentation, feature branches, commits, and merge history used to prepare the final CEN4021 Software Engineering II submission.

## Implemented User Journey

The BrewFlow prototype supports one complete café workflow:

1. Authenticate an authorized employee.
2. Review dashboard activity and low-stock alerts.
3. Capture the customer order and preparation notes.
4. Submit the ticket to the kitchen queue.
5. Advance the order through preparation statuses.
6. Record payment and generate a receipt.
7. Reduce linked inventory quantities.
8. Review reports and the audit trail.

## UX Design Priorities

The interface emphasizes speed, order accuracy, visible status progression, error prevention, role clarity, and synchronized operational information.

## Functional Testing Documentation

The Deliverable 5 testing package contains 15 functional test cases covering:

- Successful and unsuccessful login
- Disabled-account validation
- Role-based access restrictions
- Dashboard data
- Empty-order validation
- Order creation and total calculations
- Kitchen status progression
- Payment workflow guards
- Insufficient-payment validation
- Receipt generation
- Inventory deductions and low-stock alerts
- Duplicate-payment prevention
- Audit logging
- Logout and session protection

The documented execution result is 15 passed and 0 failed.

