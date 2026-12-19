"""Builds patrons.json from Tebex payments and gives out Patron ranks automatically.

Needs the secret TEBEX_SECRET. Ranks are only given when GRANT_RANKS is "true";
otherwise the log just shows who would get one.
"""
import datetime
import json
import os
import sys
import time
import urllib.error
import urllib.request
from decimal import Decimal

# ---------- Settings ----------
CURRENCY = "EUR"
TIERS = [  # lowest first: total spent from this amount -> rank, Tebex package ID
    {"name": "PATRON", "min": 100, "package": 7888212},
    {"name": "PATRON+", "min": 200, "package": 7888213},
    {"name": "PATRON++", "min": 300, "package": 7888215},
]
HIDDEN = []  # players who do not want to be on the website, e.g. ["Name1"]
# ------------------------------

API = os.environ.get("TEBEX_API", "https://plugin.tebex.io")
SECRET = os.environ.get("TEBEX_SECRET", "").strip()
GRANT = os.environ.get("GRANT_RANKS", "").strip().lower() == "true"
PAUSE = float(os.environ.get("TEBEX_PAUSE", "0.3"))


def call(method, path, body=None):
    request = urllib.request.Request(
        API + path,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "X-Tebex-Secret": SECRET,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "patron-sync/1.0",
        },
    )
    # Only reads are retried: repeating a grant could give it twice.
    for attempt in range(4 if method == "GET" else 1):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                text = response.read()
                return json.loads(text) if text else None
        except urllib.error.HTTPError as error:
            if method != "GET" or attempt == 3 or (error.code != 429 and error.code < 500):
                raise
        except urllib.error.URLError:
            if method != "GET" or attempt == 3:
                raise
        time.sleep(5 * (attempt + 1))


def all_payments():
    seen, page = set(), 1
    while True:
        result = call("GET", f"/payments?paged=1&page={page}")
        for payment in result["data"]:
            if payment["id"] not in seen:
                seen.add(payment["id"])
                yield payment
        if page >= int(result["last_page"]):
            return
        page += 1
        time.sleep(PAUSE)


def level_for(total):
    return sum(1 for tier in TIERS if total >= tier["min"])


def load(path, default):
    try:
        with open(path, encoding="utf-8") as file:
            return json.load(file)
    except FileNotFoundError:
        return default


def save(path, data):
    with open(path, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=2, ensure_ascii=False)
        file.write("\n")


def main():
    if not SECRET:
        sys.exit("TEBEX_SECRET is missing.")
    package_level = {tier["package"]: i for i, tier in enumerate(TIERS, 1)}
    players, skipped, count = {}, 0, 0

    for payment in all_payments():
        count += 1
        person = payment.get("player") or {}
        name = person.get("name")
        if payment.get("status") != "Complete" or not name:
            continue
        key = (person.get("uuid") or name).replace("-", "").lower()
        entry = players.setdefault(
            key, {"name": name, "date": "", "total": Decimal(0), "bought": 0, "has": 0})
        date = payment.get("date") or ""
        if date >= entry["date"]:  # newest name wins after a name change
            entry["name"], entry["date"] = name, date
        amount = Decimal(str(payment.get("amount") or 0))
        owned = max((package_level.get(int(p["id"]), 0)
                     for p in payment.get("packages") or []), default=0)
        entry["has"] = max(entry["has"], owned)
        if amount > 0:
            entry["bought"] = max(entry["bought"], owned)  # bought on sale still counts
            if payment["currency"]["iso_4217"] == CURRENCY:
                entry["total"] += amount
            else:
                skipped += 1

    granted = load("granted.json", {})
    hidden = {name.lower() for name in HIDDEN}
    groups = {i: [] for i in range(1, len(TIERS) + 1)}
    failed = False

    for key, entry in sorted(players.items(), key=lambda item: -item[1]["total"]):
        level = max(level_for(entry["total"]), entry["bought"])
        if not level:
            continue
        if entry["name"].lower() not in hidden:
            groups[level].append(entry["name"])
        if level <= max(entry["has"], granted.get(key, 0)):
            continue
        tier = TIERS[level - 1]
        if not GRANT:
            print(f"TEST: {entry['name']} would get {tier['name']}")
            continue
        try:
            call("POST", "/payments", {
                "note": "Automatic Patron rank (total spent)",
                "packages": [{"id": tier["package"], "options": {}}],
                "price": 0,
                "ign": entry["name"],
            })
        except (urllib.error.URLError, TimeoutError) as error:
            print(f"ERROR: {entry['name']} did not get {tier['name']}: {error}")
            failed = True
            continue
        granted[key] = level
        save("granted.json", granted)
        print(f"{entry['name']} got {tier['name']}")
        time.sleep(PAUSE)

    save("granted.json", granted)
    save("patrons.json", {
        "updated": datetime.datetime.now(datetime.timezone.utc).date().isoformat(),
        "tiers": [{"name": TIERS[i - 1]["name"], "players": groups[i]}
                  for i in range(len(TIERS), 0, -1)],
    })
    print(f"{count} payments read, {sum(map(len, groups.values()))} patrons listed.")
    if skipped:
        print(f"{skipped} payments were not in {CURRENCY} and were not counted.")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
