"""Railway API fallback using Windows curl; never prints authentication tokens."""
import argparse
import json
from pathlib import Path
import subprocess


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("query", type=Path)
    parser.add_argument("--variables", type=Path)
    parser.add_argument("--summarize-schema", action="store_true")
    args = parser.parse_args()
    settings = json.loads((Path.home() / ".railway" / "config.json").read_text(encoding="utf-8"))
    user = settings.get("user") or {}
    token = user.get("accessToken") or user.get("token")
    if not token:
        raise SystemExit("Railway login token is unavailable; no credentials were printed.")
    payload = {"query": args.query.read_text(encoding="utf-8")}
    if args.variables:
        payload["variables"] = json.loads(args.variables.read_text(encoding="utf-8"))
    config = "\n".join([
        'url = "https://backboard.railway.com/graphql/v2"',
        'request = "POST"',
        'header = "Content-Type: application/json"',
        "header = " + json.dumps("Authorization: Bearer " + token),
        "data = " + json.dumps(json.dumps(payload)),
    ])
    retries = "0" if "mutation" in payload["query"].lower() else "2"
    result = subprocess.run(["curl.exe", "--ipv4", "--silent", "--show-error", "--connect-timeout", "10",
                             "--max-time", "25", "--retry", retries, "--retry-max-time", "60", "--config", "-"],
                            input=config, capture_output=True, text=True)
    if result.returncode:
        raise SystemExit(f"Railway connection failed: {result.stderr.strip()}")
    body = json.loads(result.stdout)
    if args.summarize_schema and body.get("data", {}).get("mutations"):
        wanted = {"volumeCreate", "volumeInstanceCreate", "serviceInstanceUpdate", "serviceDomainCreate"}
        body["data"]["mutations"]["fields"] = [item for item in body["data"]["mutations"]["fields"] if item["name"] in wanted]
    print(json.dumps(body))
    if body.get("errors"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
