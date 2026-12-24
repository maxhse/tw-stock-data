import json, sys, urllib.request
sys.path.insert(0, "engine")
import us
for s in us.EXTRA:
    try:
        m = json.loads(us.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{s}?range=5d&interval=1d"))["chart"]["result"][0]["meta"]
        print("NAME", s, us.EXTRA[s], "|", m.get("longName"), "|", m.get("fullExchangeName"), m.get("regularMarketPrice"))
    except Exception as e:
        print("NAME", s, "失敗", e)
