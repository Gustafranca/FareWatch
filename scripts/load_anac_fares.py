#!/usr/bin/env python3
"""Load ANAC's international fare microdata (INTERNACIONAL_YYYY-MM.CSV, zipped or not) into core.anac_fare_sold.

  python3 scripts/load_anac_fares.py data/*.zip

Streams row by row, so memory stays flat. The months found in the files replace the same months in the
table, in one transaction: re-running is safe and a bad file changes nothing. Handles the layouts ANAC
has used: three header spellings, comma or dot decimals, and the 2023 files with a row number and no class.
"""
import csv
import io
import re
import subprocess
import sys
import zipfile
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PSQL = ["docker", "compose", "exec", "-T", "timescaledb", "sh", "-c",
        'psql -v ON_ERROR_STOP=1 -q -At --single-transaction -U "$POSTGRES_USER" -d "$POSTGRES_DB" "$@"', "sh"]
NO_VALUE = {"", "NA", "9"}


def number(text):
    text = text.strip()
    return float(text.replace(".", "").replace(",", ".") if "," in text else text)


def sources(paths):
    for p in paths:
        if zipfile.is_zipfile(p):
            with zipfile.ZipFile(p) as z:
                for name in sorted(z.namelist()):
                    with z.open(name) as f:
                        yield name, f
        else:
            with open(p, "rb") as f:
                yield Path(p).name, f


def rows(name, handle):
    reader = csv.reader(io.TextIOWrapper(handle, "latin-1", newline=""), delimiter=";")
    width = len(next(reader))
    if width not in (9, 10):
        sys.exit(f"{name}: unexpected layout with {width} columns")
    expected = re.search(r"(\d{4})-(\d{2})", name)
    for r in reader:
        if width == 10:
            year, month, airline, origin, dest, back, c_out, c_back, fare, seats = (x.strip() for x in r)
        else:
            _, year, month, airline, origin, dest, back, fare, seats = (x.strip() for x in r)
            c_out = c_back = ""
        if expected and (int(year), int(month)) != (int(expected[1]), int(expected[2])):
            sys.exit(f"{name}: row for {year}-{month}")
        yield (int(year), int(month), airline, origin, dest, "" if back == "9999" else back,
               "" if c_out in NO_VALUE else c_out, "" if c_back in NO_VALUE else c_back,
               f"{number(fare):.2f}", int(number(seats)))


def main(paths):
    if not paths:
        sys.exit(__doc__)
    cols = "year, month, airline_icao, origin_icao, destination_icao, return_icao, class_out, class_back, fare_usd, seats"
    proc = subprocess.Popen(PSQL + [
        "-c", "CREATE TEMP TABLE stage (LIKE core.anac_fare_sold)",
        "-c", f"\\copy stage ({cols}) FROM pstdin WITH (FORMAT csv)",
        "-c", "DELETE FROM core.anac_fare_sold t USING (SELECT DISTINCT year, month FROM stage) s WHERE t.year = s.year AND t.month = s.month",
        "-c", f"INSERT INTO core.anac_fare_sold ({cols}) SELECT {cols} FROM stage",
    ], cwd=ROOT, stdin=subprocess.PIPE, text=True, encoding="utf-8")
    out = csv.writer(proc.stdin, lineterminator="\n")
    want = defaultdict(lambda: [0, 0, 0])  # month -> rows, seats, fare in cents
    seen = set()
    try:
        for name, handle in sources(paths):
            if name in seen:
                sys.exit(f"{name} appears twice")
            seen.add(name)
            for r in rows(name, handle):
                out.writerow(r)
                w = want[(r[0], r[1])]
                w[0] += 1
                w[1] += r[9]
                w[2] += round(float(r[8]) * 100)
    except BaseException:
        proc.kill()  # psql never sees the end of the data, so nothing is committed
        raise
    proc.stdin.close()
    if proc.wait():
        sys.exit("load failed, nothing was changed")
    got = subprocess.run(PSQL + ["-F", ",", "-c", "SELECT year, month, count(*), sum(seats), (sum(fare_usd) * 100)::bigint "
                                 "FROM core.anac_fare_sold GROUP BY 1, 2"], cwd=ROOT, text=True, capture_output=True, check=True).stdout
    table = {(int(y), int(m)): [int(n), int(s), int(c)] for y, m, n, s, c in (x.split(",") for x in got.split())}
    wrong = [k for k, v in want.items() if table.get(k) != v]
    print(f"{sum(v[0] for v in want.values())} rows, {len(want)} months, {len(wrong)} months differ from the files")
    if wrong:
        sys.exit(f"mismatch in {sorted(wrong)}")


if __name__ == "__main__":
    main(sys.argv[1:])
