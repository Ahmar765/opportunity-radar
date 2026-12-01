"""Compare visible address extraction at bounded HTML response sizes."""
import json
from pathlib import Path
import sys
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from salon_verifier import app

url = "https://www.lakecountrysalons.com/"
request = urllib.request.Request(url, headers={"User-Agent": "SalonVerifier/1.0 (+local review)"})
with app.OPENER.open(request, timeout=20) as response:
    raw = response.read(2_000_000)
    final_url = response.geturl()
for limit in (300_000, 1_000_000, 2_000_000):
    parser = app.TextOnly()
    parser.feed(raw[:limit].decode("utf-8", errors="replace"))
    text = " ".join(parser.parts)
    print(json.dumps({"limit": limit, "received": len(raw), "textLength": len(text),
                      "addresses": app.addresses(text, city="Oconomowoc")}), flush=True)
Path(__file__).with_name("lake-page.private.json").write_text(json.dumps({"url": final_url, "text": text}), encoding="utf-8")
