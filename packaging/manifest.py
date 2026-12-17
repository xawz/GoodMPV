"""Makes update.json for a release: manifest.py <dist\\GoodMPV> <out\\update.json>"""
import json, os, re, sys, hashlib
root, out = sys.argv[1:3]
here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
version = re.search(r'VERSION = "([\d.]+)"', open(os.path.join(here, "goodmpv", "version.py"), encoding="utf-8").read()).group(1)
notes = json.load(open(os.path.join(here, "goodmpv", "whatsnew.json"), encoding="utf-8"))
if notes[0]["version"] != version:
    sys.exit(f"whatsnew.json starts with {notes[0]['version']}, but this is version {version}: write what's new first.")
files = {}
for d, _, names in os.walk(root):
    for n in names:
        p = os.path.join(d, n); rel = os.path.relpath(p, root).replace("\\", "/")
        if rel.split("/")[0].lower() == "data":
            sys.exit("STOPPED: a data folder (someone's settings) is in the build.")
        files[rel] = [os.path.getsize(p), hashlib.sha256(open(p, "rb").read()).hexdigest()]
json.dump({"version": version, "zip": "GoodMPV-windows.zip", "notes": notes[:10], "files": files}, open(out, "w", encoding="utf-8"), ensure_ascii=False)
print(version, len(files), "files")
