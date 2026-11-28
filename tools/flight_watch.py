"""Hlídání cen letenek přes knihovnu fli (Google Flights).

Příklad:
    python tools/flight_watch.py --origin PRG --destination AGP \
        --dates 2026-12-18:2026-12-22 --max-price 2500 --to pbruha@fav.zcu.cz

Pošle e-mail jen tehdy, když je nejlevnější nalezená cena pod --max-price
(bez --max-price se pošle vždy). SMTP údaje se čtou z proměnných prostředí:
    FLIGHT_SMTP_HOST, FLIGHT_SMTP_PORT (výchozí 587), FLIGHT_SMTP_USER,
    FLIGHT_SMTP_PASSWORD, FLIGHT_SMTP_FROM

Skript volá příkaz `fli` a čte jeho JSON výstup. Pole výsledků a `price`
odpovídají zdrojům fli (fli/cli/utils.py), ale ještě nebyla ověřena na živých datech.
"""

from __future__ import annotations

import argparse
import json
import os
import smtplib
import subprocess
import sys
from datetime import date, timedelta
from email.message import EmailMessage


def parse_dates(spec: str) -> list[str]:
    """Přijme 'YYYY-MM-DD' nebo rozsah 'YYYY-MM-DD:YYYY-MM-DD' (včetně krajních dnů)."""
    if ":" not in spec:
        date.fromisoformat(spec)
        return [spec]
    start_s, end_s = spec.split(":", 1)
    start, end = date.fromisoformat(start_s), date.fromisoformat(end_s)
    if end < start:
        raise ValueError("konec rozsahu je před začátkem")
    days = (end - start).days
    return [(start + timedelta(days=i)).isoformat() for i in range(days + 1)]


def cheapest_for_date(origin: str, destination: str, day: str) -> tuple[float | None, str | None, dict]:
    """Vrátí (nejnižší cena, měna, surová data) pro jeden den, nebo (None, None, chybový JSON)."""
    cmd = ["fli", "flights", origin, destination, day, "--format", "json"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None, None, {"error": proc.stderr.strip() or "neplatný JSON z fli"}
    if not payload.get("success"):
        return None, None, payload
    best_price, best_currency = None, None
    for item in payload.get("flights", []):
        price = item.get("price")
        if isinstance(price, (int, float)) and (best_price is None or price < best_price):
            best_price, best_currency = float(price), item.get("currency")
    return best_price, best_currency, payload


def send_email(to: str, subject: str, body: str) -> None:
    host = os.environ.get("FLIGHT_SMTP_HOST")
    if not host:
        raise RuntimeError("Chybí FLIGHT_SMTP_HOST, e-mail nelze odeslat.")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = os.environ.get("FLIGHT_SMTP_FROM") or os.environ.get("FLIGHT_SMTP_USER", "")
    msg["To"] = to
    msg.set_content(body)
    port = int(os.environ.get("FLIGHT_SMTP_PORT", "587"))
    with smtplib.SMTP(host, port, timeout=60) as smtp:
        smtp.starttls()
        smtp.login(os.environ["FLIGHT_SMTP_USER"], os.environ["FLIGHT_SMTP_PASSWORD"])
        smtp.send_message(msg)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--origin", required=True, help="IATA kód odletu, např. PRG")
    ap.add_argument("--destination", required=True, help="IATA kód příletu, např. AGP")
    ap.add_argument("--dates", required=True, help="Datum nebo rozsah: YYYY-MM-DD[:YYYY-MM-DD]")
    ap.add_argument("--max-price", type=float, default=None, help="Upozornit jen pod touto cenou")
    ap.add_argument("--to", required=True, help="E-mail pro upozornění")
    args = ap.parse_args()

    results: list[tuple[str, float, str | None]] = []
    errors: list[str] = []
    for day in parse_dates(args.dates):
        price, currency, data = cheapest_for_date(args.origin, args.destination, day)
        if price is None:
            err = data.get("error") or data.get("message") or json.dumps(data.get("error", data), ensure_ascii=False)
            errors.append(f"{day}: {err}")
            continue
        results.append((day, price, currency))

    if not results:
        print("Žádná cena nenalezena:\n" + "\n".join(errors), file=sys.stderr)
        return 1

    day, best, currency = min(results, key=lambda r: r[1])
    summary = f"{args.origin} → {args.destination}: nejlevněji {best:.0f} {currency or ''} dne {day}"
    print(summary)
    for d, p, c in sorted(results):
        print(f"  {d}: {p:.0f} {c or ''}")
    if errors:
        print("Dny bez výsledku:\n  " + "\n  ".join(errors))

    if args.max_price is not None and best >= args.max_price:
        print(f"Cena {best:.0f} není pod limitem {args.max_price:.0f}, e-mail se neposílá.")
        return 0

    body = summary + "\n\n" + "\n".join(f"{d}: {p:.0f} {c or ''}" for d, p, c in sorted(results))
    send_email(args.to, f"Letenky {args.origin}-{args.destination}: {best:.0f} {currency or ''}", body)
    print(f"E-mail odeslán na {args.to}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
