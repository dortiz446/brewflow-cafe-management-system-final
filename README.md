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

- manager - full operational demo
- cashier - order and payment functions
- kitchen - kitchen queue
- inventory - inventory screen
- admin - administrator access
- disabled - disabled-account validation

## Tests

Run `pytest -q`.
