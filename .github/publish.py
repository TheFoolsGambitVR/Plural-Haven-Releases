"""Promote a matched Windows and Android pair. Never tag the transfer branch."""
import hashlib
import json
import os
from pathlib import Path
import re
from urllib.request import Request, urlopen

repo = os.environ["GITHUB_REPOSITORY"]
ref = os.environ["GITHUB_REF_NAME"]
if not re.fullmatch(r"incoming/[0-9]+-[0-9]+", ref):
    raise ValueError("Unexpected delivery branch")


def api(path, method="GET", data=None, upload=False):
    host = "uploads" if upload else "api"
    headers = {"Authorization": "Bearer " + os.environ["GH_TOKEN"],
               "Content-Type": "application/octet-stream" if upload else "application/json"}
    if data is not None and not upload:
        data = json.dumps(data).encode()
    request = Request(f"https://{host}.github.com/repos/{repo}/{path}",
                      headers=headers, data=data, method=method)
    with urlopen(request, timeout=240) as response:
        return json.loads(response.read() or "null")


def version(tag):
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
        raise ValueError("Invalid release version")
    return tuple(map(int, tag[1:].split(".")))


def promote():
    meta = json.loads(Path("delivery.json").read_text())
    tag = "v" + meta["version"]
    build = int(meta["build"])
    files = ["PluralHavenSetup.exe", "PluralHaven.apk"]
    for name in files:
        if hashlib.sha256(Path(name).read_bytes()).hexdigest() != meta["hashes"][name]:
            raise ValueError("Corrupt transfer: " + name)
    current = api("releases/latest")
    if version(tag) <= version(current["tag_name"]):
        print("Verified both packages. Already published or superseded:", tag)
        return
    if not re.fullmatch(r"[A-Za-z0-9 -]+", meta["channel"]):
        raise ValueError("Invalid channel")
    notes = "\n".join("- " + " ".join(n.splitlines()) for n in meta["notes"])
    checks = "".join(meta["hashes"][name] + "  " + name + "\n" for name in files)
    Path("SHA256SUMS.txt").write_text(checks)
    files.append("SHA256SUMS.txt")
    body = (f"Build {build} for Windows x64 and Android. Back up before updating. "
            "The Windows installer is unsigned.\n\n## Changes\n" + notes +
            "\n\n## SHA-256\n\n```text\n" + checks + "```")
    spec = dict(tag_name=tag, target_commitish="main", draft=True,
                name=f"Plural Haven {meta['channel']} {tag[1:]}", body=body)
    draft = next((r for r in api("releases?per_page=100")
                  if r["draft"] and r["tag_name"] == tag), None)
    if draft:
        if draft["name"] != spec["name"] or draft["target_commitish"] != "main":
            raise ValueError("Conflicting manual draft")
        draft = api("releases/" + str(draft["id"]), "PATCH", spec)
    else:
        draft = api("releases", "POST", spec)
    path = "releases/" + str(draft["id"])
    existing = {a["name"]: a for a in draft["assets"]}
    if set(existing) - set(files):
        raise ValueError("Unexpected draft attachments")
    for name in files:
        data = Path(name).read_bytes()
        expected = "sha256:" + hashlib.sha256(data).hexdigest()
        old = existing.get(name)
        if old and old.get("digest") == expected:
            continue
        if old:
            api("releases/assets/" + str(old["id"]), "DELETE")
        result = api(path + "/assets?name=" + name, "POST", data, upload=True)
        if result.get("digest") != expected or result["state"] != "uploaded":
            raise ValueError("Upload failed verification: " + name)
    if version(api("releases/latest")["tag_name"]) >= version(tag):
        raise ValueError("Another release was published during upload")
    print(api(path, "PATCH", dict(draft=False, make_latest="true"))["html_url"])


if __name__ == "__main__":
    promote()
    # Keep failed transfers available for retry, remove completed temporary refs.
    if api("git/ref/heads/" + ref)["object"]["sha"] == os.environ["GITHUB_SHA"]:
        api("git/refs/heads/" + ref, "DELETE")
