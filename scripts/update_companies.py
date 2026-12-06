#!/usr/bin/env python3
"""Enrich the company pins in data/static.js with sourced figures from Wikidata (keyless).

For each headquarters entry: find its Wikidata item, then take the latest revenue, net income,
employees, market capitalisation, stock ticker, website and Wikipedia link. Money is converted to
US dollars with today's exchange rate (open.er-api.com). Every figure keeps its year.

Matches are automatic. If one is wrong, pin the right item in QID below, e.g. "Shell": "Q154950".
"""
import json, re, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timezone

UA = {"User-Agent": "world-economy-map/1.0 (https://github.com/xaviermascarenhasenergy-lgtm/world-economy-map) python-urllib"}
API = "https://www.wikidata.org/w/api.php?"
QID = {"Airbus": "Q2311", "Volkswagen": "Q156578"}  # manual overrides: name -> Wikidata id
ALIAS = {"Arm": "Arm Holdings", "Dell": "Dell Technologies", "MSC": "Mediterranean Shipping Company", "ADM": "Archer Daniels Midland",
         "JBS": "JBS S.A.", "Broadcom": "Broadcom Inc.", "Carrefour": "Carrefour Group", "SMIC": "Semiconductor Manufacturing International Corporation",
         "Rafael": "Rafael Advanced Defense Systems", "CATL": "Contemporary Amperex Technology", "Bunge": "Bunge Global", "Nutrien": "Nutrien Ltd",
         "xAI": "xAI company", "Foxconn": "Hon Hai Precision Industry"}  # better search terms
BUSINESS_PROPS = ("P159", "P452", "P414", "P1128", "P2139", "P2226", "P1454")

def get(url):
    for i in range(6):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=40) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            err = e
            wait = int(e.headers.get("Retry-After") or 0) if e.code == 429 else 0
            time.sleep(max(wait, 5 * (i + 1)))
        except Exception as e:
            err = e; time.sleep(3 + 3 * i)
    raise err

def companies():
    src = open("data/static.js", encoding="utf-8").read()
    return [(m[0], m[1]) for m in re.findall(r'^\s*\["([^"]+)","(\w+)","hq"', src, re.M)]

def search(name):
    q = ALIAS.get(name) or re.sub(r"\s*\(.*?\)", "", name)
    d = get(API + urllib.parse.urlencode(dict(action="wbsearchentities", search=q, language="en", type="item", limit=6, format="json")))
    return [r["id"] for r in d.get("search", [])]

def entities(ids, props="claims|labels|descriptions|sitelinks"):
    out = {}
    ids = list(dict.fromkeys(ids))
    for i in range(0, len(ids), 50):
        d = get(API + urllib.parse.urlencode(dict(action="wbgetentities", ids="|".join(ids[i:i+50]), props=props, languages="en", sitefilter="enwiki", format="json")))
        out.update(d.get("entities", {}))
        time.sleep(0.5)
    return out

def best(claims, prop):
    """Latest statement by point-in-time (P585), preferring preferred rank."""
    sts = [s for s in claims.get(prop, []) if s.get("rank") != "deprecated" and s["mainsnak"].get("datavalue")]
    if not sts:
        return None
    def when(s):
        t = ((s.get("qualifiers") or {}).get("P585") or [{}])[0].get("datavalue", {}).get("value", {}).get("time", "")
        return (s.get("rank") == "preferred", t)
    s = max(sts, key=when)
    t = when(s)[1]
    return s, (int(t[1:5]) if t else None)

def quantity(claims, prop):
    r = best(claims, prop)
    if not r:
        return None
    s, year = r
    v = s["mainsnak"]["datavalue"]["value"]
    unit = v.get("unit", "1").rsplit("/", 1)[-1]
    return dict(v=float(v["amount"]), unit=unit, year=year)

def main(out="data/companies.json"):
    rows = companies()
    cand = {}
    for name, _ in rows:
        try:
            cand[name] = [QID[name]] if name in QID else search(name)
        except Exception as e:
            print("search failed:", name, e, file=sys.stderr); cand[name] = []
        time.sleep(1.0)
    ents = entities([q for ids in cand.values() for q in ids])
    chosen = {}
    for name, sector in rows:
        for q in cand[name]:
            e = ents.get(q, {})
            if name in QID or any(p in e.get("claims", {}) for p in BUSINESS_PROPS):
                chosen[name] = q; break
    # currency units -> ISO codes
    units = set()
    for q in chosen.values():
        c = ents[q]["claims"]
        for p in ("P2139", "P2295", "P2226"):
            x = quantity(c, p)
            if x and x["unit"].startswith("Q"):
                units.add(x["unit"])
    cur = {}
    if units:
        for q, e in entities(list(units), props="claims").items():
            r = best(e.get("claims", {}), "P498")
            if r:
                cur[q] = r[0]["mainsnak"]["datavalue"]["value"]
    try:
        fx = get("https://open.er-api.com/v6/latest/USD")["rates"]
    except Exception as e:
        print("fx:", e, file=sys.stderr); fx = {"USD": 1}
    # exchange names for tickers
    exch = {}
    tick_ex = set()
    for q in chosen.values():
        for s in ents[q]["claims"].get("P414", []):
            dv = s["mainsnak"].get("datavalue")
            if dv: tick_ex.add(dv["value"]["id"])
    if tick_ex:
        for q, e in entities(list(tick_ex), props="labels").items():
            exch[q] = e.get("labels", {}).get("en", {}).get("value", "")

    items = {}
    for name, sector in rows:
        q = chosen.get(name)
        if not q:
            continue
        e = ents[q]; c = e.get("claims", {})
        rec = dict(qid=q, label=e.get("labels", {}).get("en", {}).get("value"), desc=e.get("descriptions", {}).get("en", {}).get("value"))
        for key, p in (("revenue", "P2139"), ("netIncome", "P2295"), ("mcap", "P2226")):
            x = quantity(c, p)
            if x:
                code = cur.get(x["unit"])
                usd = x["v"] / fx[code] if code and code in fx else None
                if usd and usd > (1.5e12 if key != "mcap" else 6e12):
                    continue  # implausible value (usually a currency or unit error in Wikidata)
                rec[key] = dict(v=x["v"], cur=code, usd=round(usd) if usd else None, year=x["year"])
        x = quantity(c, "P1128")
        if x:
            rec["employees"] = dict(v=int(x["v"]), year=x["year"])
        for s in c.get("P414", []):
            t = ((s.get("qualifiers") or {}).get("P249") or [{}])[0].get("datavalue", {}).get("value")
            dv = s["mainsnak"].get("datavalue")
            if t and dv:
                rec["ticker"] = t; rec["exchange"] = exch.get(dv["value"]["id"], ""); break
        w = best(c, "P856")
        if w:
            rec["website"] = w[0]["mainsnak"]["datavalue"]["value"]
        wl = e.get("sitelinks", {}).get("enwiki", {}).get("title")
        if wl:
            rec["wiki"] = "https://en.wikipedia.org/wiki/" + urllib.parse.quote(wl.replace(" ", "_"))
        items[name] = rec
    if not items:
        print("nothing matched; keeping existing file", file=sys.stderr); return
    json.dump(dict(updated=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                   source="Wikidata (CC0); currency converted at open.er-api.com rates", items=items),
              open(out, "w"), ensure_ascii=False, indent=0)
    print(f"companies: matched {len(items)} of {len(rows)}")
    for name, _ in rows:
        r = items.get(name)
        print(f"  {name} -> {r['qid']} {r['label']!r} {r.get('desc')!r}" if r else f"  {name} -> NO MATCH")

if __name__ == "__main__":
    main(*sys.argv[1:2])
