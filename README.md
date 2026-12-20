# patrons

Patron = how much a player has spent in the Vincent Vanilla store in total:
**PATRON** from 100 EUR, **PATRON+** from 200 EUR, **PATRON++** from 300 EUR.

`sync.py` runs every 30 minutes (`.github/workflows/patrons.yml`). It reads every Tebex payment
and:

* writes `patrons.json`, which the store's Patrons page shows (players in `HIDDEN` are left out);
* while the variable `GRANT_RANKS` is `true`, gives, raises or lowers each player's rank to match
  what they spent. Without it the log only shows what would change (`TEST: ...`).

## How a rank is given

Through a 0 EUR Tebex payment of one hidden package in the disabled category
"Patron (automatic, hidden)". Each package is also set to "disable it entirely" (Visibility tab), so
it can't be bought through a direct link; it can still be given by manual payment. If grants ever
fail with a Tebex error about the package, try turning that switch off. Tebex runs the package's
commands on the EU server, even if the player is offline:

| Package | ID | Commands |
| --- | --- | --- |
| PATRON (automatic) | 7893766 | `lp user {username} parent add patron`, removes `patron_plus` and `patron_plusplus` |
| PATRON+ (automatic) | 7893767 | adds `patron_plus`, removes the other two |
| PATRON++ (automatic) | 7893768 | adds `patron_plusplus`, removes the other two |
| Patron removed (automatic) | 7893769 | removes all three |

The VincentCore `/patron` module turns the LuckPerms group into the in-game perks, and the
Discord bot gives the roles and posts the thank-you.

## Refunds and chargebacks

Refunded or charged-back payments stop counting. If a player's total drops below their tier, the
next run lowers or removes the rank, but only a rank the script gave itself (`granted.json`). If
more than 3 ranks would be lowered in one run, it lowers none and the run fails, because that
looks like a fault. If they really are right, set the variable `ALLOW_MASS_LOWER` to `true` for
one run.

## By hand, in Tebex

* **Give a rank:** create a 0 EUR manual payment of one of the tier packages above. The script
  never lowers a rank given that way; if the player spends more, it still raises it.
* **Take a rank away for good:** refund the player's newest Patron payment. The script then leaves
  that player alone (no rank, not on the page) until a newer Patron payment exists.
* Don't give Patron groups with `/lp` by hand: the script can't see those, and its next change for
  that player replaces them.

Payments in another currency are converted to EUR at the ECB rate of the payment's day
(frankfurter.dev).

Tests: `python -m unittest test_sync`
