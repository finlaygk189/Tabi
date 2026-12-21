# 旅 Tabi

A trip planner for planning with friends, running on my own server over Tailscale next to [Yotei](https://github.com/finlaygk189/Yotei), Kintore and Sekai.

- **Trips** have their own people. Invite someone to a trip with a one-use link. They make a login and can add and change everything on that trip, and they never see trips they're not on.
- **Plan:** a countdown, a map of everything pinned, and the days one by one, grouped by city ("Set cities" fills in a run of days at once). Each day shows its bookings and planned places in time order. Tap a day to add notes or drop places onto it.
- **Places:** the list of things to see, which replaces a shared spreadsheet. Must-dos (★), votes (♥) so you can see who wants what, a pin on the map (search OpenStreetMap by name), a planned day and time, rough cost, notes and links. Tick places off as you go.
- **Bookings:** flights, trains, places to stay, tickets, visa and insurance, with times and reference numbers (tap to copy), plus a shared to-do list with who's doing what and by when.
- **Money:** a £ ⇄ local converter (European Central Bank rates via Frankfurter, or your own rate), what the trip has cost, your share, and who owes who in the fewest payments. Costs can be in any currency.
  - **Splitting:** equally, by exact amounts (put it all against one person if they owe the lot), or **by item**. One person can pay, or several can each pay part.
  - **Receipts:** take a photo and Tabi reads the items and total (Tesseract, English, Chinese and Japanese; best effort, so check it). Tap who had each item; service, tax and tips are shared in proportion. The photo is kept with the cost, shrunk and with location data removed.
  - **Paying back:** each cost shows who owes what, and either of you can tap **Paid ✓** once it's paid. **Mark as paid** in Who owes who squares everything up in one go.
- **Budget:** a daily spending budget each, in the local money. Money shows what's left today and whether the trip is over or under so far, counting your share of every cost.
- **Weather:** each day's forecast for its city on the plan, up to about two weeks ahead (Open-Meteo).
- **Diary:** a few lines and photos for each day (tap a day). Everyone on the trip writes their own; **Diary** on the plan shows them all, day by day.
- **Phrase cards:** "Hello", "How much is this?" and your own phrases, shown big on screen. Places can have their name and address in the local language, with **Show to driver** for taxis.
- **Checklists:** ready-made to-dos for China, a Japan working holiday and packing.
- **Calendar link:** subscribe to a trip in your phone's calendar (bookings, cities and planned places). Trip dates also show in Yotei as time off.
- **Phone reminders** (ntfy): when someone else adds a cost, 2 hours before flights and trains, and each morning of the trip with the day's plan and check-outs. Each person sets their own topic in Settings.
- **Apps menu** (top right, the same in every app): hop to your other apps. A mate sees Tabi and their own Sekai.
- **Savings:** a trip can show your savings goal from Yotei. Only the server's owner sees it.
- **No signal:** opened from the home screen on the secure address, the last copy of each trip stays readable abroad or on a plane. Changes need signal.

## Running it

On the server (Yotei already set up at `~/Yotei`):

```bash
cd ~ && git clone https://github.com/finlaygk189/Tabi.git
cd Tabi && bash deploy/setup.sh
```

It uses Yotei's password (leave the username box empty to log in), links to Yotei for the savings goal, adds a hub tile, backs up nightly at 03:50 to `~/tabi-backups`, and serves on port 5080. With Tailscale HTTPS certificates on, it's also at `https://<machine>.<tailnet>.ts.net:8446`. Yotei's 04:00 update keeps it up to date, and so does Settings › Update now.

`flask seed` (run by setup) starts you off with the China trip (10–31 July 2027, with the must-dos) and a private Japan trip.

Flask and SQLite on the server, plain JavaScript in the browser, and [Leaflet](https://leafletjs.com) (BSD-2, in `frontend/vendor`) with OpenStreetMap for the map.
