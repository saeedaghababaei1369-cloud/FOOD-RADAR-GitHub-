import requests
import feedparser
import sqlite3
import hashlib
import time
from urllib.parse import urlparse, parse_qs, unquote, urlunparse

DB = "data/radar.db"
HEADERS = {"User-Agent": "Mozilla/5.0 (Android 13; Mobile) AppleWebKit/537.36 Chrome/120 Safari/537.36"}
TIMEOUT = 20

def canonical(url):
    url = unquote(url.strip())
    try:
        p = urlparse(url)
        if "duckduckgo.com" in p.netloc:
            target = parse_qs(p.query).get("uddg")
            if target:
                url = target[0]
                p = urlparse(url)
        if p.scheme not in ("http", "https"):
            return ""
        return urlunparse((p.scheme, p.netloc.lower(), p.path.rstrip("/"), "", "", ""))
    except Exception:
        return ""

def setup():
    con = sqlite3.connect(DB)
    con.execute("""
    CREATE TABLE IF NOT EXISTS result_sources(
      id INTEGER PRIMARY KEY,
      result_id INTEGER NOT NULL,
      engine TEXT,
      query TEXT,
      discovered_at TEXT DEFAULT CURRENT_TIMESTAMP,
      UNIQUE(result_id,engine,query)
    )""")
    con.commit()
    con.close()

def save(query, title, url, snippet, engine):
    url = canonical(url)
    if not url:
        return False
    con = sqlite3.connect(DB)
    cur = con.cursor()
    cur.execute("SELECT id FROM search_results WHERE url=?", (url,))
    row = cur.fetchone()
    is_new = row is None
    if is_new:
        cur.execute("""
        INSERT OR IGNORE INTO search_results
        (query,title,url,snippet,engine,domain,relevance_score)
        VALUES(?,?,?,?,?,?,?)
        """, (query,title,url,snippet,engine,urlparse(url).netloc,0))
        cur.execute("SELECT id FROM search_results WHERE url=?", (url,))
        row = cur.fetchone()
        is_new = cur.rowcount > 0 if row is None else is_new
    if row:
        cur.execute("""
        INSERT OR IGNORE INTO result_sources(result_id,engine,query)
        VALUES(?,?,?)
        """, (row[0],engine,query))
    con.commit()
    con.close()
    return is_new

def bing(q):
    u = "https://www.bing.com/search"
    r = requests.get(u, params={"q":q,"format":"rss"}, headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    f = feedparser.parse(r.text)
    return [(x.get("title",""),x.get("link",""),x.get("summary","")) for x in f.entries]

def google_news(q):
    u = "https://news.google.com/rss/search"
    r = requests.get(u, params={"q":q+"&hl=fa&gl=IR&ceid=IR:fa"}, headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    f = feedparser.parse(r.text)
    return [(x.get("title",""),x.get("link",""),x.get("summary","")) for x in f.entries]

def duckduckgo(q):
    u = "https://html.duckduckgo.com/html/"
    r = requests.post(u, data={"q":q}, headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(r.text, "html.parser")
    out = []
    for a in soup.select("a.result__a"):
        box = a.find_parent(class_="result")
        sn = box.select_one(".result__snippet") if box else None
        out.append((a.get_text(" ",strip=True),a.get("href",""),sn.get_text(" ",strip=True) if sn else ""))
    return out

def mojeek(q):
    u = "https://www.mojeek.com/search"
    r = requests.get(u, params={"q":q}, headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(r.text, "html.parser")
    out = []
    for a in soup.select("a.ob"):
        box = a.find_parent()
        out.append((a.get_text(" ",strip=True),a.get("href",""),box.get_text(" ",strip=True)[:500] if box else ""))
    return out

ENGINES = {
    "bing": bing,
    "google_news": google_news,
    "duckduckgo": duckduckgo,
    "mojeek": mojeek
}

def run(queries):
    setup()
    for q in queries:
        for name, fn in ENGINES.items():
            received = new = errors = 0
            started = time.time()
            try:
                results = fn(q)
                received = len(results)
                for title,url,snippet in results:
                    if save(q,title,url,snippet,name):
                        new += 1
            except Exception as e:
                errors += 1
                print("ERROR", name, str(e)[:250])
            con = sqlite3.connect(DB)
            con.execute(
                "INSERT INTO search_runs(query,source,results_count,notes) VALUES(?,?,?,?)",
                (q,name,received,
                 f"received={received}; new_unique_urls={new}; errors={errors}; seconds={time.time()-started:.1f}")
            )
            con.commit()
            con.close()
            print(f"{name}: received={received}, new={new}, errors={errors}")
            time.sleep(2)

if __name__ == "__main__":
    with open("data/queries.txt", encoding="utf-8") as f:
        queries = [x.strip() for x in f if x.strip() and not x.startswith("#")]
    run(queries)
