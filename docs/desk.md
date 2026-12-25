# The reception desk

One screen for the clinic's front desk, plus a login and an owner-only settings
page. It is built into the booking app, not beside it: the desk writes the same
`appointments` rows the patient pages read, so a booking taken by phone is on the
public page immediately and a cancellation frees the slot for the next patient.

## What the desk can do

| Action | Route | Effect |
| --- | --- | --- |
| Mark arrived | `POST /desk/appt/<id>/arrived` | status `attended` (from booked, confirmed, no_show) |
| Mark no-show | `POST /desk/appt/<id>/no_show` | status `no_show`; the slot stays blocked |
| Cancel | `POST /desk/appt/<id>/cancel` | status `cancelled`; the slot is free again |
| Move | `POST /desk/appt/<id>/move` | new doctor and/or slot, same booking code |
| Phone booking | `POST /desk/book` | new row with `source='desk'`, status `confirmed` |
| Look up | `GET /desk?q=` | by booking code, full mobile, or the last digits of it |
| Owner settings | `/desk/settings` | services, prices, visit length, doctors and hours |

Everything is a status change or a booking into a free slot. There is no route
that deletes a row, charges money, exports data, or stores anything clinical.

## Why no-show does not free the slot

The unique index treats `no_show` as live:

```sql
WHERE status IN ('booked','confirmed','attended','no_show')
```

A patient who did not turn up must not silently hand the time back to the public
page, because the desk may still be holding the room, calling the patient, or
running late. The slot comes back only when the desk cancels the appointment.
This is checked by acceptance test 5.

## Access

- Two roles: `owner` and `staff`, both stored in `users` with Argon2id hashes.
- Sessions are signed cookies, HttpOnly, Secure, SameSite=Lax, 12 hours absolute
  and 4 hours idle. A session is dropped when either limit passes.
- Five wrong passwords lock that username for 15 minutes; fifteen attempts from
  one address in ten minutes are refused outright.
- The settings page and every settings POST check the role on the server, so a
  staff login gets 403 rather than a hidden form.
- The desk is not linked from any public page, sends `X-Robots-Tag: noindex`,
  and `/robots.txt` disallows `/desk` and `/demo`.

## One clinic per instance

Isolation is by deployment: each clinic gets its own database file and its own
`CLINIC_SECRET`, so a session signed for one instance is not accepted by another
and no query can reach another clinic's rows. The acceptance suite's test 6 runs
two instances and checks both halves of that.

## Times

Slot starts are stored as clinic-local wall-clock strings (`YYYY-MM-DD HH:MM`,
Africa/Cairo), never as UTC, so a 23:50 slot stays on its date and a 00:20 slot
on the next one. A shift whose end clock is at or before its start clock runs
past midnight; its after-midnight slots belong to the next calendar date, which
is the date the desk sees them under. Acceptance test 10 covers it.

## Testing

`acceptance.py` runs the twelve promises against a live instance over HTTPS. Test
11 asserts on the schema of the database the instance is using, and test 9 seeds
200 appointments into a local instance and measures the render.

```bash
python3 acceptance.py --base https://127.0.0.1:5100 \
    --owner owner:pass --staff reception:pass --db /tmp/clinic-a/clinic.db \
    --keyfile /tmp/clinic-a/clinic.key
```

The suite creates its own bookings with a per-run name suffix, and cancels what
it created when it is done; nothing is deleted, because the product does not
delete.
