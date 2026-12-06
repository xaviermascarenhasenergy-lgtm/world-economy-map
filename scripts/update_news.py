#!/usr/bin/env python3
"""Fetch free economic RSS feeds, geotag each headline, rank by importance, write data/news.json.

Standard library only. Runs in GitHub Actions on a schedule (see .github/workflows/update-news.yml).
Geotagging is keyword-based: the first strong place match in the title (then the summary) wins.
Importance = keyword weight + how many different outlets carry a similar story + freshness.
"""
import html, json, re, sys, time, urllib.request
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree as ET

FEEDS = {
    "BBC Business": "https://feeds.bbci.co.uk/news/business/rss.xml",
    "CNBC Economy": "https://www.cnbc.com/id/20910258/device/rss/rss.html",
    "Al Jazeera Economy": "https://www.aljazeera.com/xml/rss/all.xml",
    "The Guardian Business": "https://www.theguardian.com/uk/business/rss",
    "NYT Business": "https://rss.nytimes.com/services/xml/rss/nyt/Business.xml",
    "DW Business": "https://rss.dw.com/rdf/rss-en-bus",
    "France 24 Business": "https://www.france24.com/en/business-tech/rss",
    "Nikkei Asia": "https://asia.nikkei.com/rss/feed/nar",
    "SCMP Economy": "https://www.scmp.com/rss/92/feed",
    "Economic Times": "https://economictimes.indiatimes.com/news/economy/rssfeeds/1373380680.cms",
    "OilPrice": "https://oilprice.com/rss/main",
    "MercoPress": "https://en.mercopress.com/rss/economy",
    "Google News Business": "https://news.google.com/rss/headlines/section/topic/BUSINESS?hl=en-US&gl=US&ceid=US:en",
}

# Official sources: (url, place label, lat, lon, category). Every item is kept (newest few per feed),
# placed at the institution unless the headline names another place.
GOV_FEEDS = {
    "Federal Reserve": ("https://www.federalreserve.gov/feeds/press_all.xml", "Washington, US (Fed)", 38.893, -77.046, "central-banks"),
    "European Central Bank": ("https://www.ecb.europa.eu/rss/press.html", "Frankfurt, Germany (ECB)", 50.109, 8.703, "central-banks"),
    "Bank of England": ("https://www.bankofengland.co.uk/rss/news", "London, UK (BoE)", 51.514, -0.088, "central-banks"),
    "Bank of Japan": ("https://www.boj.or.jp/en/rss/whatsnew.xml", "Tokyo, Japan (BoJ)", 35.686, 139.772, "central-banks"),
    "Reserve Bank of India": ("https://www.rbi.org.in/pressreleases_rss.xml", "Mumbai, India (RBI)", 18.932, 72.836, "central-banks"),
    "IMF": ("https://www.imf.org/en/News/RSS?Language=ENG", "Washington, US (IMF)", 38.899, -77.044, "government"),
    "WTO": ("https://www.wto.org/library/rss/latest_news_e.xml", "Geneva, Switzerland (WTO)", 46.224, 6.148, "trade"),
    "US SEC": ("https://www.sec.gov/news/pressreleases.rss", "Washington, US (SEC)", 38.899, -77.009, "regulation"),
    "US Treasury": ("https://home.treasury.gov/news/press-releases/feed", "Washington, US (Treasury)", 38.898, -77.034, "government"),
    "UK Treasury": ("https://www.gov.uk/search/news-and-communications.atom?organisations%5B%5D=hm-treasury", "London, UK (Treasury)", 51.502, -0.128, "government"),
    "European Commission": ("https://ec.europa.eu/commission/presscorner/api/rss?language=en", "Brussels, Belgium (EU)", 50.844, 4.382, "government"),
}
FED_REGISTER = "https://www.federalregister.gov/api/v1/documents.json?per_page=60&order=newest&conditions%5Bsignificant%5D=1&conditions%5Btype%5D%5B%5D=RULE&conditions%5Btype%5D%5B%5D=PRORULE"
GOV_PER_FEED = 3
REG_WORDS = re.compile(r"\b(rule|regulat|directive|law|sanction|ban|guidance|consultation|fine[sd]?|enforcement|licen[cs]|charges)", re.I)
GOV_SKIP = re.compile(r"auction|collateral|statistical notice|held by the bank|reappoint|appoint|sleeping rough|work experience|interview with|vacanc|tender|calendar|holiday|schedule of", re.I)
FR_AGENCIES = ("treasury", "commerce", "securities-and-exchange", "commodity-futures", "federal-reserve", "federal-deposit", "comptroller",
               "consumer-financial", "trade-representative", "international-trade", "industry-and-security", "energy-department", "foreign-assets",
               "federal-energy-regulatory", "internal-revenue", "agriculture-department", "federal-trade-commission")

# Keyword -> weight. Matched on lower-cased title + summary.
WEIGHTS = {
    "recession": 4, "gdp": 3, "inflation": 3, "interest rate": 3, "rate cut": 3, "rate hike": 3, "central bank": 3,
    "federal reserve": 3, "the fed": 3, "ecb": 3, "bank of japan": 3, "pboc": 3, "tariff": 3, "sanction": 3,
    "trade war": 4, "trade deal": 3, "export ban": 3, "opec": 3, "oil price": 3, "brent": 2, "crude": 2, "lng": 2,
    "default": 3, "debt": 2, "bond yield": 2, "treasury": 2, "stock market": 2, "sell-off": 2, "selloff": 2,
    "jobs": 2, "unemployment": 2, "payroll": 3, "imf": 3, "world bank": 2, "oecd": 2, "currency": 2, "yuan": 2,
    "chip": 2, "semiconductor": 2, "nvidia": 2, "tsmc": 2, "ai ": 1, "shipping": 2, "strait": 2, "canal": 2,
    "supply chain": 2, "merger": 2, "acquisition": 2, "bankrupt": 3, "strike": 1, "gold": 1, "copper": 1,
    "wheat": 1, "cobalt": 2, "rare earth": 2, "pipeline": 2, "budget": 2, "deficit": 2, "growth": 1, "economy": 1,
}
OFF_TOPIC = ("football", "celebrity", "recipe", "horoscope", "premier league", "nba", "nfl", "oscars", "royal family")

# Place gazetteer: phrase -> (label, lat, lon). Longer phrases are tried first.
PLACES = {
 "strait of hormuz":("Strait of Hormuz",26.55,56.4),"hormuz":("Strait of Hormuz",26.55,56.4),"red sea":("Red Sea",20,38.5),
 "suez":("Suez Canal",30.6,32.33),"panama canal":("Panama Canal",9.1,-79.7),"malacca":("Strait of Malacca",2.5,101.3),
 "taiwan strait":("Taiwan Strait",24.5,119.6),"black sea":("Black Sea",43.4,34),"south china sea":("South China Sea",12,114),
 "wall street":("New York, US",40.71,-74.01),"federal reserve":("Washington, US",38.89,-77.04),"the fed":("Washington, US",38.89,-77.04),
 "white house":("Washington, US",38.9,-77.04),"washington":("Washington, US",38.9,-77.04),"silicon valley":("Silicon Valley, US",37.39,-122.0),
 "new york":("New York, US",40.71,-74.01),"california":("California, US",36.8,-119.4),"texas":("Texas, US",31.0,-99.0),"detroit":("Detroit, US",42.33,-83.05),
 "ecb":("Frankfurt, Germany",50.11,8.68),"european central bank":("Frankfurt, Germany",50.11,8.68),"frankfurt":("Frankfurt, Germany",50.11,8.68),
 "european union":("Brussels, Belgium",50.85,4.35),"eu ":("Brussels, Belgium",50.85,4.35),"brussels":("Brussels, Belgium",50.85,4.35),"eurozone":("Frankfurt, Germany",50.11,8.68),"euro zone":("Frankfurt, Germany",50.11,8.68),
 "bank of england":("London, UK",51.51,-0.09),"london":("London, UK",51.51,-0.13),"opec":("Vienna, Austria",48.21,16.37),
 "imf":("Washington, US",38.9,-77.04),"world bank":("Washington, US",38.9,-77.04),"oecd":("Paris, France",48.86,2.27),"wto":("Geneva, Switzerland",46.22,6.14),
 "bank of japan":("Tokyo, Japan",35.69,139.77),"tokyo":("Tokyo, Japan",35.68,139.75),"beijing":("Beijing, China",39.9,116.4),"shanghai":("Shanghai, China",31.23,121.47),
 "hong kong":("Hong Kong",22.32,114.17),"shenzhen":("Shenzhen, China",22.54,114.06),"mumbai":("Mumbai, India",19.08,72.88),"new delhi":("New Delhi, India",28.61,77.21),
 "seoul":("Seoul, South Korea",37.57,126.98),"taipei":("Taipei, Taiwan",25.03,121.56),"singapore":("Singapore",1.29,103.85),"jakarta":("Jakarta, Indonesia",-6.2,106.85),
 "dubai":("Dubai, UAE",25.2,55.27),"riyadh":("Riyadh, Saudi Arabia",24.71,46.68),"tehran":("Tehran, Iran",35.69,51.39),"moscow":("Moscow, Russia",55.75,37.62),
 "kyiv":("Kyiv, Ukraine",50.45,30.52),"paris":("Paris, France",48.86,2.35),"berlin":("Berlin, Germany",52.52,13.4),"rome":("Rome, Italy",41.9,12.5),
 "madrid":("Madrid, Spain",40.42,-3.7),"istanbul":("Istanbul, Turkey",41.01,28.98),"lagos":("Lagos, Nigeria",6.52,3.38),"johannesburg":("Johannesburg, South Africa",-26.2,28.05),
 "nairobi":("Nairobi, Kenya",-1.29,36.82),"cairo":("Cairo, Egypt",30.04,31.24),"sao paulo":("São Paulo, Brazil",-23.55,-46.63),"são paulo":("São Paulo, Brazil",-23.55,-46.63),
 "buenos aires":("Buenos Aires, Argentina",-34.6,-58.38),"mexico city":("Mexico City, Mexico",19.43,-99.13),"toronto":("Toronto, Canada",43.65,-79.38),"ottawa":("Ottawa, Canada",45.42,-75.7),
 "sydney":("Sydney, Australia",-33.87,151.21),"davos":("Davos, Switzerland",46.8,9.84),"zurich":("Zurich, Switzerland",47.37,8.54),
 # countries and demonyms -> capital or economic centre
 "united states":("United States",38.9,-77.04),"u.s.":("United States",38.9,-77.04),"us ":("United States",38.9,-77.04),"american":("United States",38.9,-77.04),
 "china":("China",39.9,116.4),"chinese":("China",39.9,116.4),"japan":("Japan",35.68,139.75),"japanese":("Japan",35.68,139.75),
 "india":("India",28.61,77.21),"indian":("India",28.61,77.21),"germany":("Germany",52.52,13.4),"german":("Germany",52.52,13.4),
 "britain":("United Kingdom",51.51,-0.13),"british":("United Kingdom",51.51,-0.13),"uk ":("United Kingdom",51.51,-0.13),"france":("France",48.86,2.35),"french":("France",48.86,2.35),
 "italy":("Italy",41.9,12.5),"italian":("Italy",41.9,12.5),"spain":("Spain",40.42,-3.7),"netherlands":("Netherlands",52.37,4.9),"dutch":("Netherlands",52.37,4.9),
 "switzerland":("Switzerland",46.95,7.45),"swiss":("Switzerland",46.95,7.45),"sweden":("Sweden",59.33,18.06),"norway":("Norway",59.91,10.75),"poland":("Poland",52.23,21.01),
 "russia":("Russia",55.75,37.62),"russian":("Russia",55.75,37.62),"ukraine":("Ukraine",50.45,30.52),"turkey":("Turkey",39.93,32.86),"turkish":("Turkey",39.93,32.86),
 "saudi":("Saudi Arabia",24.71,46.68),"iran":("Iran",35.69,51.39),"iranian":("Iran",35.69,51.39),"iraq":("Iraq",33.31,44.37),"israel":("Israel",32.08,34.78),
 "qatar":("Qatar",25.29,51.53),"uae":("UAE",24.47,54.37),"emirates":("UAE",24.47,54.37),"egypt":("Egypt",30.04,31.24),"nigeria":("Nigeria",9.08,7.4),
 "south africa":("South Africa",-25.75,28.19),"kenya":("Kenya",-1.29,36.82),"ethiopia":("Ethiopia",9.0,38.75),"congo":("DR Congo",-4.32,15.31),"ghana":("Ghana",5.6,-0.19),
 "brazil":("Brazil",-15.79,-47.88),"brazilian":("Brazil",-15.79,-47.88),"argentina":("Argentina",-34.6,-58.38),"mexico":("Mexico",19.43,-99.13),"mexican":("Mexico",19.43,-99.13),
 "canada":("Canada",45.42,-75.7),"canadian":("Canada",45.42,-75.7),"chile":("Chile",-33.45,-70.67),"peru":("Peru",-12.05,-77.04),"colombia":("Colombia",4.71,-74.07),"venezuela":("Venezuela",10.48,-66.9),
 "australia":("Australia",-35.28,149.13),"australian":("Australia",-35.28,149.13),"new zealand":("New Zealand",-41.29,174.78),"indonesia":("Indonesia",-6.2,106.85),
 "vietnam":("Vietnam",21.03,105.85),"thailand":("Thailand",13.76,100.5),"malaysia":("Malaysia",3.14,101.69),"philippines":("Philippines",14.6,120.98),
 "south korea":("South Korea",37.57,126.98),"korea":("South Korea",37.57,126.98),"korean":("South Korea",37.57,126.98),"taiwan":("Taiwan",25.03,121.56),
 "pakistan":("Pakistan",33.68,73.05),"bangladesh":("Bangladesh",23.81,90.41),"sri lanka":("Sri Lanka",6.93,79.85),"kazakhstan":("Kazakhstan",51.17,71.45),
 "greece":("Greece",37.98,23.73),"portugal":("Portugal",38.72,-9.14),"ireland":("Ireland",53.35,-6.26),"belgium":("Belgium",50.85,4.35),"austria":("Austria",48.21,16.37),
 "hungary":("Hungary",47.5,19.04),"czech":("Czechia",50.08,14.44),"romania":("Romania",44.43,26.1),"denmark":("Denmark",55.68,12.57),"finland":("Finland",60.17,24.94),
 "europe":("Europe",50.11,8.68),"asia":None,"africa":None,"global":None,"world":None,
}
CATS = [("central-banks",("central bank","rate cut","rate hike","interest rate","fed ","ecb","bank of")),
        ("energy",("oil","crude","brent","gas","lng","opec","pipeline","refin","power price","electricity")),
        ("trade",("tariff","trade","export","import","sanction","customs")),
        ("shipping",("shipping","freight","port","canal","strait","tanker","container")),
        ("commodities",("gold","copper","iron ore","wheat","cocoa","coffee","sugar","cobalt","lithium","metal","grain")),
        ("markets",("stock","shares","index","bond","yield","dollar","currency","bitcoin","market")),
        ("deals",("merger","acquire","acquisition","takeover","deal","ipo","buy ")),
        ("policy",("budget","tax","deficit","minister","government","regulat","law")),
        ("macro",("gdp","inflation","jobs","unemployment","payroll","growth","recession","economy","pmi"))]

UA = "Mozilla/5.0 (compatible; world-economy-map/1.0)"
PHRASES = sorted(PLACES, key=len, reverse=True)

def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read()

def text(el, *names):
    for n in names:
        for child in el:
            if child.tag.split('}')[-1] == n and (child.text or child.attrib.get("href")):
                return (child.text or child.attrib.get("href") or "").strip()
    return ""

def clean(s):
    s = re.sub(r"<[^>]+>", " ", html.unescape(s or ""))
    return re.sub(r"\s+", " ", s).strip()

def parse(xml_bytes, source):
    root = ET.fromstring(xml_bytes)
    out = []
    for it in root.iter():
        if it.tag.split('}')[-1] not in ("item", "entry"):
            continue
        title = clean(text(it, "title"))
        link = text(it, "link")
        if not link:
            for c in it:
                if c.tag.split('}')[-1] == "link" and c.attrib.get("href"):
                    link = c.attrib["href"]
        summary = clean(text(it, "description", "summary", "content"))[:300]
        raw = text(it, "pubDate", "published", "updated", "date")
        try:
            dt = parsedate_to_datetime(raw) if raw and raw[0].isalpha() else datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        except Exception:
            dt = None
        if title:
            out.append(dict(title=title, url=link, summary=summary, dt=dt, source=source))
    return out

def geotag(title, summary):
    for blob in (" " + title.lower() + " ", " " + summary.lower() + " "):
        for p in PHRASES:
            if p in blob:
                v = PLACES[p]
                if v:
                    return v
    return None

def score(item, now):
    blob = (item["title"] + " " + item["summary"]).lower() + " "
    if any(re.search(r"\b" + re.escape(w) + r"\b", blob) for w in OFF_TOPIC):
        return -1
    s = sum(w for k, w in WEIGHTS.items() if k in blob)
    if s < 2:  # needs a real economic keyword, not just freshness
        return -1
    if item["dt"]:
        age_h = (now - item["dt"]).total_seconds() / 3600
        s += max(0, 3 - age_h / 12)
    return s

def tokens(t):
    return {w for w in re.findall(r"[a-z]{4,}", t.lower())} - {"says", "said", "with", "from", "that", "this", "will", "after", "over", "into"}

def main(out_path="data/news.json", hours=48, keep=60):
    now = datetime.now(timezone.utc)
    items, ok = [], []
    for name, url in FEEDS.items():
        try:
            items += parse(fetch(url), name)
            ok.append(name)
        except Exception as e:
            print(f"skip {name}: {e}", file=sys.stderr)
        time.sleep(0.5)
    gov_rows = []
    for name, (url, label, lat, lon, cat) in GOV_FEEDS.items():
        try:
            got = [g for g in parse(fetch(url), name) if (not g["dt"] or now - g["dt"] <= timedelta(days=7)) and not GOV_SKIP.search(g["title"])]
            got.sort(key=lambda g: g["dt"] or now, reverse=True)
            for g in got[:GOV_PER_FEED]:
                blob = (g["title"] + " " + g["summary"]).lower()
                c = "regulation" if cat != "central-banks" and REG_WORDS.search(blob) else cat
                g.update(place=(label, lat, lon), cat=c, score=score(g, now) if score(g, now) > 0 else 2, tok=tokens(g["title"]))
                gov_rows.append(g)
            ok.append(name)
        except Exception as e:
            print(f"skip {name}: {e}", file=sys.stderr)
        time.sleep(0.5)
    try:
        req = urllib.request.Request(FED_REGISTER, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=20) as r:
            fr = json.loads(r.read())
        econ = [d for d in (fr.get("results") or []) if any(a.get("slug", "").startswith(FR_AGENCIES) or any(k in a.get("slug", "") for k in FR_AGENCIES) for a in d.get("agencies", []))]
        for d in econ[:6]:
            agencies = ", ".join(a.get("name", "") for a in d.get("agencies", []) if a.get("name"))[:80]
            dt = datetime.fromisoformat(d["publication_date"]).replace(tzinfo=timezone.utc)
            gov_rows.append(dict(title=d["title"], url=d.get("html_url", ""), summary=(f"{d.get('type','')}: " + (d.get("abstract") or agencies or ""))[:300],
                                 dt=dt, source="US Federal Register", place=("Washington, US (Federal Register)", 38.894, -77.019), cat="regulation", score=4, tok=tokens(d["title"])))
        ok.append("US Federal Register")
    except Exception as e:
        print(f"skip Federal Register: {e}", file=sys.stderr)

    seen, rows = set(), []
    for it in items:
        key = re.sub(r"\W+", "", it["title"].lower())[:80]
        if key in seen or (it["dt"] and now - it["dt"] > timedelta(hours=hours)):
            continue
        seen.add(key)
        s = score(it, now)
        place = geotag(it["title"], it["summary"])
        if s < 3 or not place:
            continue
        it.update(score=s, place=place, tok=tokens(it["title"]))
        rows.append(it)
    # cross-outlet boost: similar headlines from other sources
    for a in rows:
        others = {b["source"] for b in rows if b is not a and b["source"] != a["source"] and len(a["tok"] & b["tok"]) >= 3}
        a["score"] += 2 * len(others)
    rows.sort(key=lambda r: r["score"], reverse=True)
    rows = rows[:keep] + gov_rows
    if not rows:
        print("no stories found; keeping the existing file", file=sys.stderr)
        return
    ranked = sorted((r["score"] for r in rows), reverse=True)
    hi = ranked[min(len(ranked) - 1, 9)]; mid = ranked[min(len(ranked) - 1, 29)]
    jitter = {}
    out_items = []
    for i, r in enumerate(rows):
        label, lat, lon = r["place"]
        n = jitter.get(label, 0); jitter[label] = n + 1
        lat += 0.35 * (n % 3) * (1 if n % 2 else -1); lon += 0.35 * (n // 3)  # spread stacked pins
        cat = r.get("cat") or next((c for c, kws in CATS if any(k in (r["title"] + " " + r["summary"]).lower() for k in kws)), "macro")
        out_items.append(dict(id=i, title=r["title"], summary=r["summary"], place=label, lat=round(lat, 3), lon=round(lon, 3),
                              cat=cat, imp=3 if r["score"] >= hi else 2 if r["score"] >= mid else 1,
                              date=r["dt"].date().isoformat() if r["dt"] else now.date().isoformat(), source=r["source"], url=r["url"]))
    data = dict(updated=now.strftime("%Y-%m-%dT%H:%M:%SZ"), mode="live",
                note=f"Auto-updated from {len(ok)} free news and official feeds and placed by keyword matching, so some pins land on a capital rather than the exact spot.",
                items=out_items)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=0)
    print(f"wrote {len(out_items)} stories from {len(ok)} feeds")

if __name__ == "__main__":
    main(*sys.argv[1:2])
