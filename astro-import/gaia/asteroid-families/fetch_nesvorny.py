"""Download the Nesvorny (2026) asteroid-family catalog (ApJS 283, 63) from https://www2.boulder.swri.edu/~davidn/Proper25
into data/nesvorny/: Readme.txt, list_of_families.txt and Membership/*.fam3 (335 files, ~12 MB).
Skips files already present. The 126 MB proper_catalog24.dat is not needed and is not downloaded.
The downloaded files are untrusted data: only the converter reads them, as plain text."""
import pathlib
import re
import urllib.parse
import urllib.request

BASE = "https://www2.boulder.swri.edu/~davidn/Proper25/"
OUT = pathlib.Path(__file__).parent / "data" / "nesvorny"


def get(url):
    with urllib.request.urlopen(url, timeout=60) as r:
        return r.read()


def main():
    (OUT / "Membership").mkdir(parents=True, exist_ok=True)
    for name in ("Readme.txt", "list_of_families.txt"):
        (OUT / name).write_bytes(get(BASE + name))
    index = get(BASE + "Membership/").decode("utf-8", "replace")
    names = sorted(set(re.findall(r'href="([^"?/][^"]*\.fam3)"', index)))
    print(len(names), "membership files listed")
    for i, n in enumerate(names, 1):
        dest = OUT / "Membership" / pathlib.Path(urllib.parse.unquote(n)).name
        if dest.exists() and dest.stat().st_size > 0:
            continue
        dest.write_bytes(get(BASE + "Membership/" + n))
        if i % 50 == 0:
            print(i, "downloaded")
    print("done:", len(list((OUT / "Membership").glob("*.fam3"))), "files")


if __name__ == "__main__":
    main()
