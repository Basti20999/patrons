"""Builds patrons.json from Tebex payments and keeps each player's Patron rank in line with
what they spent in total.

A rank is set with a 0 EUR Tebex payment of one hidden package. A tier package adds its
LuckPerms group and removes the other two, so the same packages also lower a rank after a
refund; REMOVE_PACKAGE takes all three away. The script only lowers ranks it gave itself
(granted.json), at most MAX_LOWERED in one run.

By hand, in Tebex: a 0 EUR manual payment of a tier package gives that rank (the script never
lowers it; spending more still raises it). Refunding a player's newest Patron payment takes
the rank away for good: the script leaves that player alone until a newer Patron payment exists.

Needs the secret TEBEX_SECRET. Ranks only change when GRANT_RANKS is "true"; otherwise the log
just shows what would change.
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
TIERS = [  # lowest first: total spent from this amount -> rank, hidden Tebex package that sets it
    {"name": "PATRON", "min": 100, "package": 7893766},
    {"name": "PATRON+", "min": 200, "package": 7893767},
    {"name": "PATRON++", "min": 300, "package": 7893768},
]
REMOVE_PACKAGE = 7893769  # hidden Tebex package that takes every Patron rank away
MAX_LOWERED = 3  # lowering more ranks than this in one run looks like a fault: lower none
HIDDEN = []  # players who do not want to be on the website, e.g. ["Name1"]
# ------------------------------

API = os.environ.get("TEBEX_API", "https://plugin.tebex.io")
RATES_API = os.environ.get("RATES_API", "https://api.frankfurter.dev/v1")
SECRET = os.environ.get("TEBEX_SECRET", "").strip()
GRANT = os.environ.get("GRANT_RANKS", "").strip().lower() == "true"
ALLOW_MASS_LOWER = os.environ.get("ALLOW_MASS_LOWER", "").strip().lower() == "true"
PAUSE = float(os.environ.get("TEBEX_PAUSE", "0.3"))
USER_AGENT = "patron-sync/1.1"


def call(method, path, body=None):
    request = urllib.request.Request(
        API + path,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "X-Tebex-Secret": SECRET,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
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


_rates = {}


def rate(currency, day):
    """What one `currency` was worth in CURRENCY on `day` (ECB), or None if unknown."""
    key = (currency, day)
    if key not in _rates:
        request = urllib.request.Request(
            f"{RATES_API}/{day or 'latest'}?base={currency}&symbols={CURRENCY}",
            headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                _rates[key] = Decimal(str(json.loads(response.read())["rates"][CURRENCY]))
        except (urllib.error.URLError, TimeoutError, KeyError, ValueError):
            _rates[key] = None
    return _rates[key]


def in_store_currency(amount, currency, date):
    if currency == CURRENCY:
        return amount
    value = rate(currency, (date or "")[:10])
    return None if value is None else (amount * value).quantize(Decimal("0.01"))


def package_level(package_id):
    """The rank a Patron package sets (0 = none), or None for any other package."""
    if package_id == REMOVE_PACKAGE:
        return 0
    for level, tier in enumerate(TIERS, 1):
        if tier["package"] == package_id:
            return level
    return None


def level_for(total):
    return sum(1 for tier in TIERS if total >= tier["min"])


def tier_name(level):
    return TIERS[level - 1]["name"] if level else "no rank"


def describe(error):
    if isinstance(error, urllib.error.HTTPError):
        try:
            body = error.read().decode("utf-8", "replace").strip()
        except OSError:
            body = ""
        return f"HTTP {error.code} {body[:300]}".strip()
    return str(error)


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


def read_players():
    """Each customer by UUID: name, total spent, the highest tier package bought with money
    and the newest Patron payment (given, bought, lowered or taken back)."""
    players, skipped, count = {}, 0, 0
    for payment in all_payments():
        count += 1
        person = payment.get("player") or {}
        name = person.get("name")
        if not name:
            continue
        key = (person.get("uuid") or name).replace("-", "").lower()
        entry = players.setdefault(key, {
            "name": name, "date": "", "total": Decimal(0), "bought": 0, "newest": None})
        date = payment.get("date") or ""
        complete = payment.get("status") == "Complete"
        levels = [level for level in (package_level(int(p["id"]))
                                      for p in payment.get("packages") or [])
                  if level is not None]
        if levels:
            stamp = (date, int(payment.get("id") or 0))
            if entry["newest"] is None or stamp >= entry["newest"]["stamp"]:
                entry["newest"] = {"stamp": stamp, "level": max(levels), "complete": complete}
        if not complete:
            continue
        if date >= entry["date"]:  # newest name wins after a name change
            entry["name"], entry["date"] = name, date
        amount = Decimal(str(payment.get("amount") or 0))
        if amount <= 0:
            continue
        if levels:
            entry["bought"] = max(entry["bought"], max(levels))  # bought on sale still counts
        value = in_store_currency(amount, payment["currency"]["iso_4217"], date)
        if value is None:
            skipped += 1
        else:
            entry["total"] += value
    return players, skipped, count


def main():
    if not SECRET:
        sys.exit("TEBEX_SECRET is missing.")
    players, skipped, count = read_players()
    granted = load("granted.json", {})
    hidden = {name.lower() for name in HIDDEN}
    groups = {i: [] for i in range(1, len(TIERS) + 1)}
    raises, lowers, failed = [], [], False

    for key, entry in sorted(players.items(), key=lambda item: -item[1]["total"]):
        target = max(level_for(entry["total"]), entry["bought"])
        newest = entry["newest"]
        if newest and not newest["complete"]:
            # The newest Patron payment was refunded or charged back in Tebex: the rank was
            # taken away by hand, so this player is left alone.
            if granted.pop(key, None) is not None:
                print(f"{entry['name']}: rank was taken away in Tebex, no longer changed here")
            continue
        if target and entry["name"].lower() not in hidden:
            groups[target].append(entry["name"])
        own = granted.get(key)
        current = own if own is not None else (newest["level"] if newest else 0)
        if target > current:
            raises.append((key, entry, current, target))
        elif target < current and own is not None:
            lowers.append((key, entry, current, target))

    if len(lowers) > MAX_LOWERED and not ALLOW_MASS_LOWER:
        print(f"ERROR: {len(lowers)} ranks would be lowered in one run (more than {MAX_LOWERED}), "
              "which looks like a fault, so none were lowered. If they are right, run the "
              "workflow once with the variable ALLOW_MASS_LOWER set to true.")
        for _, entry, current, target in lowers:
            print(f"  {entry['name']}: {tier_name(current)} -> {tier_name(target)}")
        lowers, failed = [], True

    for key, entry, current, target in lowers + raises:
        change = f"{entry['name']}: {tier_name(current)} -> {tier_name(target)}"
        if not GRANT:
            print(f"TEST: {change}")
            continue
        package = TIERS[target - 1]["package"] if target else REMOVE_PACKAGE
        try:
            call("POST", "/payments", {
                "note": "Automatic Patron rank (total spent)",
                "packages": [{"id": package, "options": {}}],
                "price": 0,
                "ign": entry["name"],
            })
        except (urllib.error.URLError, TimeoutError) as error:
            print(f"ERROR: {change} did not work: {describe(error)}")
            failed = True
            continue
        if target:
            granted[key] = target
        else:
            granted.pop(key, None)
        save("granted.json", granted)
        print(change)
        time.sleep(PAUSE)

    save("granted.json", granted)
    save("patrons.json", {
        "updated": datetime.datetime.now(datetime.timezone.utc).date().isoformat(),
        "tiers": [{"name": TIERS[i - 1]["name"], "players": groups[i]}
                  for i in range(len(TIERS), 0, -1)],
    })
    print(f"{count} payments read, {sum(map(len, groups.values()))} patrons listed, "
          f"{len(raises)} to raise, {len(lowers)} to lower.")
    if skipped:
        print(f"{skipped} payments were not in {CURRENCY} and had no exchange rate; not counted.")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
