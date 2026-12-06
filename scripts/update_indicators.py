#!/usr/bin/env python3
"""Build data/indicators.json from free, keyless official sources.

- IMF World Economic Outlook (DataMapper API): GDP growth, inflation, unemployment,
  government debt, fiscal balance, current account, GDP in US dollars.
- World Bank WDI: trade openness (exports + imports, % of GDP), latest year available.
- BIS central bank policy rates: latest monthly value per central bank.
Each value keeps its year so the page can say how fresh it is.
"""
import csv, io, json, sys, time, urllib.request
from datetime import datetime, timezone

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36", "Accept": "application/json, text/csv, */*", "Accept-Language": "en-US,en;q=0.9"}
IMF = "https://www.imf.org/external/datamapper/api/v1/"
IMF_METRICS = [
    ("gdp_g", "NGDP_RPCH", "Real GDP growth", "%"),
    ("infl", "PCPIPCH", "Inflation", "%"),
    ("unemp", "LUR", "Unemployment", "%"),
    ("debt", "GGXWDG_NGDP", "Government debt", "% of GDP"),
    ("fiscal", "GGXCNL_NGDP", "Budget balance", "% of GDP"),
    ("ca", "BCA_NGDPD", "Current account", "% of GDP"),
    ("gdp_usd", "NGDPD", "GDP", "US$ bn"),
]
WORLD_CODES = {"WEOWORLD": "World", "ADVEC": "Advanced economies", "OEMDC": "Emerging and developing", "EURO": "Euro area"}
EURO = ["AUT","BEL","HRV","CYP","EST","FIN","FRA","DEU","GRC","IRL","ITA","LVA","LTU","LUX","MLT","NLD","PRT","SVK","SVN","ESP","BGR"]

def get(url, tries=3):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                return r.read()
        except Exception as e:
            err = e
            time.sleep(2 + 3 * i)
    raise err

def main(out="data/indicators.json"):
    year = datetime.now(timezone.utc).year
    iso = json.load(open("data/iso2to3.json"))
    countries, world, metrics, sources = {}, {}, [], []

    try:
        names = json.loads(get(IMF + "countries"))["countries"]
    except Exception as e:
        print("imf names:", e, file=sys.stderr); names = {}
    for key, code, label, unit in IMF_METRICS:
        try:
            vals = json.loads(get(IMF + code))["values"][code]
        except Exception as e:
            print("skip", code, e, file=sys.stderr); continue
        metrics.append(dict(id=key, label=label, unit=unit, year=year, source="IMF World Economic Outlook"))
        for c, series in vals.items():
            v, vp = series.get(str(year)), series.get(str(year - 1))
            if v is None:
                continue
            row = world.setdefault(c, {"name": WORLD_CODES[c]}) if c in WORLD_CODES else countries.setdefault(c, {"name": (names.get(c) or {}).get("label", c)})
            row[key] = round(v, 2)
            if vp is not None:
                row[key + "_prev"] = round(vp, 2)
        time.sleep(1)
    if metrics:
        sources.append({"name": "IMF World Economic Outlook (DataMapper)", "url": "https://www.imf.org/external/datamapper"})

    # World Bank fallback for any IMF metric that failed (latest year with data)
    WB = {"gdp_g": ("NY.GDP.MKTP.KD.ZG", "Real GDP growth", "%"), "infl": ("FP.CPI.TOTL.ZG", "Inflation", "%"),
          "unemp": ("SL.UEM.TOTL.ZS", "Unemployment", "%"), "debt": ("GC.DOD.TOTL.GD.ZS", "Central government debt", "% of GDP"),
          "ca": ("BN.CAB.XOKA.GD.ZS", "Current account", "% of GDP"), "gdp_usd": ("NY.GDP.MKTP.CD", "GDP", "US$ bn")}
    have = {m["id"] for m in metrics}
    for key, (code, label, unit) in WB.items():
        if key in have:
            continue
        try:
            d = json.loads(get(f"https://api.worldbank.org/v2/country/all/indicator/{code}?format=json&mrnev=1&per_page=400"))
            years = []
            for r in d[1] or []:
                c, v = r.get("countryiso3code"), r.get("value")
                if not c or v is None or int(r["date"]) < year - 6:  # ignore stale values
                    continue
                if key == "gdp_usd":
                    v = v / 1e9
                if c == "WLD":
                    world.setdefault("WEOWORLD", {"name": "World"})[key] = round(v, 2)
                elif c in iso.values():
                    row = countries.setdefault(c, {"name": r["country"]["value"]})
                    row[key] = round(v, 2); row[key + "_year"] = int(r["date"]); years.append(int(r["date"]))
            if years:
                metrics.append(dict(id=key, label=label, unit=unit, year=max(set(years), key=years.count), source="World Bank WDI"))
        except Exception as e:
            print("worldbank", code, e, file=sys.stderr)
        time.sleep(0.5)
    if any(m["source"] == "World Bank WDI" for m in metrics):
        sources.append({"name": "World Bank World Development Indicators", "url": "https://data.worldbank.org"})
    order = [k for k, *_ in IMF_METRICS]
    metrics.sort(key=lambda m: order.index(m["id"]) if m["id"] in order else 99)

    try:
        d = json.loads(get("https://api.worldbank.org/v2/country/all/indicator/NE.TRD.GNFS.ZS?format=json&mrnev=1&per_page=400"))
        n = 0
        for r in d[1] or []:
            c = r.get("countryiso3code")
            if c and r.get("value") is not None and c in countries:
                countries[c]["trade"] = round(r["value"], 1); countries[c]["trade_year"] = int(r["date"]); n += 1
        if n:
            metrics.append(dict(id="trade", label="Trade openness", unit="% of GDP", year=None, source="World Bank WDI"))
            if not any(x["name"].startswith("World Bank") for x in sources):
                sources.append({"name": "World Bank World Development Indicators", "url": "https://data.worldbank.org"})
    except Exception as e:
        print("worldbank:", e, file=sys.stderr)

    rates = {}
    for url in ("https://stats.bis.org/api/v2/data/dataflow/BIS/WS_CBPOL/1.0/M.?lastNObservations=1&format=csv",
                "https://stats.bis.org/api/v1/data/WS_CBPOL/M.?lastNObservations=1&format=csv"):
        try:
            rows = list(csv.DictReader(io.StringIO(get(url).decode("utf-8-sig"))))
            for r in rows:
                area = r.get("REF_AREA") or r.get("REF_AREA:Reference area", "")[:2]
                val, per = r.get("OBS_VALUE"), r.get("TIME_PERIOD")
                if area and val not in (None, "", "NaN"):
                    rates[area[:2]] = (float(val), per)
            if rates:
                break
        except Exception as e:
            print("bis:", url, e, file=sys.stderr)
    print("bis rates:", len(rates), file=sys.stderr)
    if rates:
        for a2, (v, per) in sorted(rates.items(), key=lambda kv: kv[0] == "XM"):  # euro area last, so the ECB rate wins
            for c in (EURO if a2 == "XM" else [iso.get(a2)]):
                if c and c in countries:
                    countries[c]["rate"] = v; countries[c]["rate_date"] = per
        metrics.append(dict(id="rate", label="Policy interest rate", unit="%", year=None, source="BIS central bank policy rates"))
        sources.append({"name": "BIS central bank policy rates", "url": "https://data.bis.org/topics/CBPOL"})

    if not countries:
        print("nothing fetched; keeping existing file", file=sys.stderr); return
    json.dump(dict(updated=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), year=year,
                   metrics=metrics, sources=sources, world=world, countries=countries),
              open(out, "w"), ensure_ascii=False, separators=(",", ":"))
    print(f"indicators: {len(countries)} countries, {len(metrics)} metrics, {len(rates)} policy rates")

if __name__ == "__main__":
    main(*sys.argv[1:2])
