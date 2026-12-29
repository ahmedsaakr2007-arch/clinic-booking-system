# Three subscription products — definitions

29 December 2026. This is the single copy of the three product definitions. It
replaces the chat message of 24 December, which was the only other place they
existed.

**Only one of the three is sellable today.** The clinic can take a paying
client. The café is a one-off website project, not a subscription. CourseGate
is not quotable at all. Anything that reads as if all three are live products is
wrong.

| Product | Sellable today | Price | Price cleared |
| --- | --- | --- | --- |
| Clinic booking | Yes | 750 EGP setup, then 350 EGP/month | Yes — settled 27 Dec, Design's line |
| Café / restaurant | No subscription | One-off site, 7,500 EGP in 10 working days | No — needs its own clearance before quoting |
| CourseGate | No | None | No — not quotable |

---

## 1. Clinic booking system

**What it is.** A booking and reception system for one clinic: patients book
themselves, and the front desk runs the day from one screen.

**What the client gets**
- A booking page with her specialties, doctors, prices, visit lengths and
  working hours.
- A patient picks doctor, day and time; the slot is locked in the database, so a
  second attempt on the same slot is refused rather than double-booked.
- A booking code the patient uses to look up or cancel; cancelling frees the
  slot for the next patient.
- A reception screen for the day: who is coming, who arrived, who did not, moving
  an appointment, and taking a booking by phone.
- We enter her real data and test with her before the page is published.
- 30 minutes of support a month, no rollover, told when the cap is reached;
  service faults, security incidents and privacy requests never count against it.
- Arabic, right to left, built for a phone.

**What is excluded**
- No domain in the clinic's name (that needs paid hosting, quoted separately).
- No SMS or WhatsApp reminders.
- No online payment; the system takes no money from patients.
- No patient files, diagnosis, history or clinical notes — the schema has no such
  field, by design. It stores a name, a mobile, the patient's own short note and
  the appointment status.

**Price: 750 EGP setup, then 350 EGP/month. Cleared.**

The exact wording for a clinic that asks:

> «التركيب ٧٥٠ جنيه مرة واحدة، وبعدها ٣٥٠ في الشهر. الاشتراك بيغطي تشغيل النظام وإصلاح الأعطال، والدعم ٣٠ دقيقة في الشهر، والأعطال والأمن وطلبات الخصوصية مش بتتحسب منها. مش داخل فيه: رسايل تذكير، ولا دفع أونلاين، ولا ملفات مرضى، ولا دومين باسم العيادة.»

No annual price, no founding discount, no half-price months. If a clinic pushes
on price, 300 a month is the lowest that still covers the support the
subscription includes; at 250 it does not.

**What it costs us to run one clinic:** 0 EGP hosting on the current free
PythonAnywhere tier, about 50 EGP a month if we buy a domain, and 160-270 EGP a
month of our own time at the 6 USD/hour rate we use for our own work, almost all
of it support. Hosting is not the cost; support is.

**What has to be true before a clinic goes live**
- Her own account and database, with the encryption key in the vault the same day.
- A named person accepts responsibility for the patient-data checks and signs off.
- The clinic's own details entered and the acceptance suite run against her
  instance.

---

## 2. Café / restaurant

**What it is.** Not a product yet. What exists is a page template: menu, photos,
hours, address, a WhatsApp button and a reservation form. There is no database,
no admin screen, no QR table menu and no order record. A monthly subscription for
that would be charging rent on a page.

**What a client can buy today: a one-off website.**
- Five pages, 7,500 EGP, ten Egyptian working days.
- This figure is Design's own for the café pilot. It still needs a separate
  clearance before it is quoted to anyone.

**What is excluded**
- Any monthly subscription. There is no café subscription price and none should
  be quoted.
- Ordering, order records, table QR menus, an admin screen — none of it exists.

**What would make it a subscription:** a menu in a database, an admin screen to
edit items, prices and hours, a QR table menu, and an order record. Roughly 4-6
days of build. It becomes a monthly product only after a café says it will pay
monthly, not before.

---

## 3. CourseGate

**What it is.** A course registration platform for a training centre: catalogue
with search and filters, live seat counts, self-registration, timetable with a
clash check, credit-hour limits, a student page, and a registrar dashboard
reading the same data.

**What the client would get:** the above, on their own address, with their
courses and students loaded.

**Why it is not sellable**
- A student is identified by a signed per-browser cookie, so on a second device
  they get an empty account instead of their record. A paying centre would hit
  that in the first week.
- It holds test data we created, not a centre's data.
- It needs real logins, a database per centre, and its own instance and address.

**Price: none. Not quotable.** The internal proposal was 600 EGP/month with
1,000 EGP setup, but those are our numbers, Design never recommended them, and
the product is not ready. Do not put a price in front of a school until the
login gap is closed and a price is cleared.

---

## Where this file should live

It sits in the clinic repo because that is the only product repo this lane
maintains. When there is a company-level docs repo, move it there and leave a
pointer.
