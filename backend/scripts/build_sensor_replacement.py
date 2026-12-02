"""Build synthetic sensor replacement SQL; this script never connects to a database."""
import argparse
import csv
import json
import math
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from random import Random

PH = timezone(timedelta(hours=8))
START = date(2026, 9, 26)
# Open-Meteo archive API, retrieved 2026-10-16; grid near Calapan City.
# These are gridded daily estimates, not on-site rainfall measurements.
RAIN = [0.8, 0.0, 0.0, 0.8, 1.1, 4.5, 0.9, 1.0, 0.6, 0.3,
        3.7, 2.3, 14.3, 9.9, 22.3, 14.7, 30.5, 27.9, 19.7, 24.7, 6.7]
SOURCE = ('https://archive-api.open-meteo.com/v1/archive?latitude=13.4117'
          '&longitude=121.1803&start_date=2026-09-26&end_date=2026-10-16'
          '&daily=precipitation_sum&timezone=Asia%2FManila')


def build(until):
    rng = Random(20260926)
    slots = set()
    sessions = []
    day = START
    while day <= until.date():
        midnight = datetime.combine(day, time(), PH)
        if day == START:
            windows = [(60, 84), (96, 192)]  # 10-14; 16-next-day 08, inclusive.
        else:
            windows = [(rng.randrange(54, 72), rng.randrange(77, 91)),
                       (rng.randrange(94, 115), 144 + rng.randrange(24, 54))]
            if (day - START).days % 4 == 2:
                # Some days have a third short session before the evening run.
                windows[0] = (rng.randrange(54, 63), rng.randrange(69, 76))
                windows.insert(1, (rng.randrange(79, 83), rng.randrange(86, 91)))
        for a, b in windows:
            begin = midnight + timedelta(minutes=10*a)
            end = min(midnight + timedelta(minutes=10*b), until)
            if begin > end:
                continue
            sessions.append((begin, end))
            current = begin
            while current <= end:
                slots.add(current)
                current += timedelta(minutes=10)
        day += timedelta(days=1)

    # Simulate every 10-minute step even while recording is off, for smooth changes.
    rows = []
    current = datetime.combine(START, time(), PH)
    noise = [0.0, 0.0, 0.0]
    while current <= until:
        i = (current.date() - START).days
        rain = RAIN[i]
        hour = current.hour + current.minute / 60
        cycle = math.cos(2 * math.pi * (hour - 15) / 24)
        noise = [n * 0.88 + rng.uniform(-s, s)
                 for n, s in zip(noise, (0.035, 0.045, 0.55))]
        cooling = min(0.8, rain * 0.026)
        temp = round(28.15 + 1.05 * cycle - cooling
                     + 0.14 * math.sin(i * 1.7) + noise[0], 1)
        turb = round(11.0 + min(2, rain * 0.055)
                     + 0.8 * math.sin(i * 0.6 + hour / 5) + noise[1], 1)
        tds = round(230 + 6 * math.sin(i * 0.4) + 3 * cycle
                    - min(9, rain * 0.25) + noise[2])
        if current in slots:
            # The existing dashboard's normal pH band is exactly 7.0.
            rows.append((temp, 7.0, turb, tds, current))
        current += timedelta(minutes=10)
    return rows, sessions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--until', required=True, help='ISO timestamp including +08:00')
    args = parser.parse_args()
    until = datetime.fromisoformat(args.until)
    if until.utcoffset() is None:
        parser.error('--until must include a timezone')
    until = until.astimezone(PH).replace(second=0, microsecond=0)
    until -= timedelta(minutes=until.minute % 10)
    if not START <= until.date() <= date(2026, 10, 16):
        parser.error('Rainfall input only covers September 26 through October 16, 2026')
    rows, sessions = build(until)
    assert rows and rows[0][4] == datetime(2026, 9, 26, 10, tzinfo=PH)
    stamps = [r[4] for r in rows]
    assert stamps == sorted(set(stamps)) and stamps[-1] <= until
    assert all((b-a).total_seconds() >= 600 for a, b in zip(stamps, stamps[1:]))
    assert all(t.minute % 10 == 0 for t in stamps)
    assert all(26 <= t <= 30 and p == 7 and 5 <= u <= 25 and 100 <= d <= 325
               for t, p, u, d, _ in rows)
    for begin, end in sessions:
        expected = int((end-begin).total_seconds() // 600) + 1
        assert sum(begin <= t <= end for t in stamps) == expected
    night = [r[0] for r in rows if r[4].hour < 6 or r[4].hour >= 21]
    afternoon = [r[0] for r in rows if 12 <= r[4].hour < 17]
    assert sum(night)/len(night) < sum(afternoon)/len(afternoon)

    out = Path(__file__).resolve().parent / 'sensor_replacement_20260926_20261016'
    out.mkdir(exist_ok=True)
    backup = 'api_sensorreading_backup_20261016_' + until.strftime('%H%M')
    header = [
        '-- SYNTHETIC demonstration readings, not measured sensor observations.',
        '-- Select the correct Hostinger Django database before importing.',
        '-- Only api_sensorreading is replaced; no feeder tables are changed.',
        '-- Requires MySQL/MariaDB InnoDB; pause sensor ingestion during import.',
        '-- STOP on any SQL error; ROLLBACK before retrying. Do not skip errors.',
        '-- Recording windows are Philippine time; stored timestamps are UTC.',
        '-- Cutoff (Philippine time): ' + until.isoformat(),
        '-- Daily precipitation estimates: ' + SOURCE,
        '-- pH fixed at 7.0 to match the existing dashboard normal band.',
        '-- First window endpoints are inclusive; subsequent days vary.',
        '-- Rows: ' + str(len(rows)),
        '',
        'CREATE TABLE `' + backup + '` LIKE `api_sensorreading`;',
        'START TRANSACTION;',
        'INSERT INTO `' + backup + '` SELECT * FROM `api_sensorreading`;',
        'DELETE FROM `api_sensorreading`;',
    ]
    sql = '\n'.join(header) + '\n'
    for offset in range(0, len(rows), 400):
        values = []
        for temp, ph, turb, tds, stamp in rows[offset:offset+400]:
            utc = stamp.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
            values.append(f"({temp:.1f}, {ph:.1f}, {turb:.1f}, {tds}, '{utc}')")
        sql += ('INSERT INTO `api_sensorreading` '
                '(`temperature`, `ph`, `turbidity`, `tds`, `timestamp`) VALUES\n'
                + ',\n'.join(values) + ';\n')
    sql += ('COMMIT;\nSELECT COUNT(*) AS replacement_rows, MIN(timestamp) AS first_utc, '
            'MAX(timestamp) AS last_utc FROM `api_sensorreading`;\n')
    (out / 'replace_sensor_readings.sql').write_text(sql, encoding='utf-8')
    (out / 'restore_sensor_readings.sql').write_text(
        '-- Restore sensor readings from the backup made by this import.\n'
        '-- This also removes readings recorded after replacement.\n'
        'START TRANSACTION;\nDELETE FROM `api_sensorreading`;\n'
        'INSERT INTO `api_sensorreading` SELECT * FROM `' + backup + '`;\nCOMMIT;\n',
        encoding='utf-8')
    with (out / 'recording_windows.csv').open('w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(['start_philippine_time', 'end_philippine_time', 'readings'])
        for a, b in sessions:
            writer.writerow([a.isoformat(), b.isoformat(), int((b-a).total_seconds()/600)+1])
    (out / 'rainfall_provenance.json').write_text(json.dumps({
        'source': SOURCE, 'retrieved_date': '2026-10-16',
        'kind': 'gridded daily precipitation estimate, not pond measurement',
        'timezone': 'Asia/Manila', 'daily_mm': {
            str(START+timedelta(days=i)): rain for i, rain in enumerate(RAIN)}
    }, indent=2), encoding='utf-8')
    print(json.dumps({'rows': len(rows), 'first_ph': stamps[0].isoformat(),
                      'last_ph': stamps[-1].isoformat(), 'windows': len(sessions),
                      'temperature_range': [min(r[0] for r in rows), max(r[0] for r in rows)],
                      'night_mean': round(sum(night)/len(night), 2),
                      'afternoon_mean': round(sum(afternoon)/len(afternoon), 2),
                      'output': str(out)}, indent=2))


if __name__ == '__main__':
    main()
