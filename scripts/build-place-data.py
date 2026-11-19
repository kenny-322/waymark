"""Builds the offline place base for WAY●MARK from Wikipedia + Wikidata.

For every city in city-data.js:
  1. ru.wikipedia geosearch around the city centre;
  2. Wikidata ids for the found articles;
  3. labels, one-line descriptions and P31 (instance of) from Wikidata;
  4. keeps only real places (museum, park, monument, station...) and writes a
     compact per-city JSON file.

Usage: python scripts/build-place-data.py [--limit N] [--only id1,id2]
"""
import argparse
import io
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import urllib.error
import threading
import concurrent.futures

sys.stdout.reconfigure(encoding="utf-8")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CITY_FILE = os.path.join(ROOT, "city-data.js")
OUT_DIR = os.path.join(ROOT, "data", "places")
UA = {"User-Agent": "WAYMARK-edu/1.0 (school geography project)"}
DELAY = 0.3

# Wikidata "instance of" -> WAY●MARK category.
CATEGORY_BY_QID = {
    # museums and galleries
    "Q33506": "museum", "Q207694": "museum", "Q1007870": "museum", "Q17431399": "museum",
    "Q2087181": "museum", "Q1679542": "museum",
    # parks and gardens
    "Q22698": "park", "Q22746": "park", "Q1107656": "park", "Q167346": "park",
    "Q174782": "park", "Q43501": "park", "Q45776": "park", "Q13266": "park",
    # viewpoints
    "Q601796": "viewpoint", "Q958242": "viewpoint", "Q1139536": "viewpoint",
    # transport
    "Q928830": "transport", "Q55488": "transport", "Q11755959": "transport", "Q332823": "transport",
    # shops
    "Q11315": "shop", "Q14350": "shop", "Q132510": "shop", "Q1508232": "shop",
    # service
    "Q7075": "service", "Q16917": "service", "Q4287745": "service",
    # government
    "Q543654": "government", "Q861951": "government", "Q187765": "government",
    # attractions and architecture
    "Q570116": "attraction", "Q4989906": "attraction", "Q5003624": "attraction",
    "Q16970": "attraction", "Q2977": "attraction", "Q44613": "attraction",
    "Q32815": "attraction", "Q44539": "attraction", "Q23413": "attraction",
    "Q16560": "attraction", "Q57831": "attraction", "Q5773747": "attraction",
    "Q358": "attraction", "Q24354": "attraction", "Q153562": "attraction",
    "Q12518": "attraction", "Q39715": "attraction", "Q483453": "attraction",
    "Q12280": "attraction", "Q11303": "attraction", "Q174782": "park",
    "Q15661340": "attraction", "Q23413": "attraction", "Q15243209": "attraction",
    "Q3947": "attraction", "Q19844914": "attraction", "Q179700": "attraction",
    "Q839954": "attraction", "Q811979": "attraction", "Q1497375": "attraction",
    "Q44613": "attraction", "Q160742": "attraction", "Q1230712": "attraction",
}


def http_json(url, data=None, tries=4):
    last = None
    for attempt in range(tries):
        try:
            body = urllib.parse.urlencode(data).encode() if data else None
            headers = dict(UA)
            if body:
                headers["Content-Type"] = "application/x-www-form-urlencoded"
            request = urllib.request.Request(url, data=body, headers=headers)
            with urllib.request.urlopen(request, timeout=45) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as error:
            last = error
            # Rate limits need a real pause, transient errors a short backoff.
            time.sleep(15 if error.code == 429 else 1.5 * (attempt + 1))
        except Exception as error:  # noqa: BLE001
            last = error
            time.sleep(1.5 * (attempt + 1))
    raise last


def wiki_api(base, params):
    # POST keeps long title/id lists out of the URL (HTTP 414 otherwise).
    return http_json(base, data=params)


def parse_cities():
    source = io.open(CITY_FILE, encoding="utf-8").read()
    blocks = re.findall(r"\n  \{\n([\s\S]*?)\n  \}", source)
    cities = []
    for block in blocks:
        def field(name):
            match = re.search(name + r':\s*"([^"]*)"', block)
            return match.group(1) if match else ""
        lat = re.search(r"lat:\s*(-?[\d.]+)", block)
        lon = re.search(r"lon:\s*(-?[\d.]+)", block)
        if not lat or not lon:
            continue
        cities.append({
            "id": field("id"), "name": field("name"), "name_en": field("name_en"),
            "country": field("country"), "lat": float(lat.group(1)), "lon": float(lon.group(1))
        })
    return cities


def geosearch(city, wiki="ru"):
    data = wiki_api(f"https://{wiki}.wikipedia.org/w/api.php", {
        "action": "query", "format": "json", "list": "geosearch",
        "gscoord": f"{city['lat']}|{city['lon']}", "gsradius": "10000", "gslimit": "300"
    })
    return data.get("query", {}).get("geosearch", [])


def wikidata_ids(pages, wiki="ru"):
    ids = {}
    titles = [page["title"] for page in pages]
    for start in range(0, len(titles), 50):
        chunk = titles[start:start + 50]
        data = wiki_api(f"https://{wiki}.wikipedia.org/w/api.php", {
            "action": "query", "format": "json", "prop": "pageprops",
            "ppprop": "wikibase_item", "titles": "|".join(chunk), "redirects": "1"
        })
        for page in data.get("query", {}).get("pages", {}).values():
            qid = page.get("pageprops", {}).get("wikibase_item")
            if qid:
                ids[page.get("title")] = qid
        time.sleep(DELAY)
    return ids


def entities(qids):
    result = {}
    for start in range(0, len(qids), 50):
        chunk = qids[start:start + 50]
        data = wiki_api("https://www.wikidata.org/w/api.php", {
            "action": "wbgetentities", "format": "json", "ids": "|".join(chunk),
            "props": "labels|descriptions|claims", "languages": "ru|en"
        })
        result.update(data.get("entities", {}))
        time.sleep(DELAY)
    return result


def p31_ids(entity):
    claims = entity.get("claims", {}).get("P31", [])
    values = []
    for claim in claims:
        value = claim.get("mainsnak", {}).get("datavalue", {}).get("value", {})
        if isinstance(value, dict) and value.get("id"):
            values.append(value["id"])
    return values


def label(entity, lang):
    return entity.get("labels", {}).get(lang, {}).get("value", "")


def description(entity, lang):
    return entity.get("descriptions", {}).get(lang, {}).get("value", "")


def build_city(city, wiki="ru"):
    pages = geosearch(city, wiki)
    if not pages:
        return []
    page_qids = wikidata_ids(pages, wiki)
    qid_by_page = {}
    for title, qid in page_qids.items():
        qid_by_page[qid] = title
    unique_qids = list(qid_by_page.keys())
    data = entities(unique_qids)
    places = []
    seen = set()
    for page in pages:
        title = page["title"]
        qid = page_qids.get(title)
        if not qid:
            continue
        entity = data.get(qid)
        if not entity:
            continue
        categories = [CATEGORY_BY_QID[q] for q in p31_ids(entity) if q in CATEGORY_BY_QID]
        if not categories:
            continue
        category = categories[0]
        name = label(entity, "ru") or label(entity, "en") or title
        if not name or len(name) < 2:
            continue
        key = (name.strip().lower(), round(page["lat"], 4), round(page["lon"], 4))
        if key in seen:
            continue
        seen.add(key)
        item = {
            "id": f"wd-{qid}",
            "n": name,
            "c": category,
            "lat": round(page["lat"], 6),
            "lon": round(page["lon"], 6)
        }
        name_en = label(entity, "en")
        if name_en and name_en != name:
            item["ne"] = name_en
        desc = description(entity, "ru")
        if desc:
            item["d"] = desc[:220]
        desc_en = description(entity, "en")
        if desc_en:
            item["de"] = desc_en[:220]
        places.append(item)
    places.sort(key=lambda item: item["n"])
    return places


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--only", default="")
    parser.add_argument("--weak", action="store_true")
    args = parser.parse_args()

    cities = parse_cities()
    if args.weak:
        weak = []
        for city in cities:
            path = os.path.join(OUT_DIR, city["id"] + ".json")
            if not os.path.exists(path):
                continue
            try:
                payload = json.load(io.open(path, encoding="utf-8"))
            except Exception:
                continue
            if len(payload.get("places", [])) < 15:
                weak.append(city)
        cities = weak
        print(f"weak cities: {len(cities)}", flush=True)
    if args.only:
        wanted = set(args.only.split(","))
        cities = [city for city in cities if city["id"] in wanted]
    if args.limit:
        cities = cities[:args.limit]

    os.makedirs(OUT_DIR, exist_ok=True)
    pending = cities if args.weak else [c for c in cities if not os.path.exists(os.path.join(OUT_DIR, c["id"] + ".json"))]
    print(f"cities to build: {len(pending)} (already done: {len(cities) - len(pending)})", flush=True)
    started = time.time()
    done = 0
    lock = threading.Lock()

    def worker(city):
        nonlocal done
        path = os.path.join(OUT_DIR, city["id"] + ".json")
        try:
            if args.weak:
                # Keep the existing Russian pass and only add English articles.
                try:
                    payload = json.load(io.open(path, encoding="utf-8"))
                    places = payload.get("places", [])
                except Exception:
                    places = []
                extra = build_city(city, "en")
                known = {p["id"] for p in places}
                for item in extra:
                    if item["id"] not in known:
                        places.append(item)
                        known.add(item["id"])
                places.sort(key=lambda item: item["n"])
            else:
                places = build_city(city)
        except Exception as error:  # noqa: BLE001
            with lock:
                done += 1
                print(f"[{done}/{len(pending)}] {city['id']}: ERROR {error}", flush=True)
            return
        payload = {
            "city": city["id"],
            "generated": time.strftime("%Y-%m-%d"),
            "source": "Wikipedia / Wikidata (CC BY-SA, CC0)",
            "places": places
        }
        io.open(path, "w", encoding="utf-8").write(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        )
        with lock:
            done += 1
            print(f"[{done}/{len(pending)}] {city['id']}: {len(places)} places "
                  f"({round(time.time() - started)}s)", flush=True)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(worker, pending))
    print("done", flush=True)


if __name__ == "__main__":
    main()
