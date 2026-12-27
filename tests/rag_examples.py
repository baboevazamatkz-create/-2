import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server.terminal import scope_for, write

if __name__ == "__main__":
    write(Path(sys.argv[1]))


def load_files(c, url, folder):
    files = {}
    for path in sorted(folder.iterdir()):
        scope = scope_for(path.name)
        res = (
            c.post(
                url + "/upload",
                files={"file": (path.name, path.read_bytes())},
                params={"scope": scope},
            )
            .raise_for_status()
            .json()
        )
        addr = url + "/docs/" + res["uploaded"]
        d = c.get(addr).json()
        files[path.name] = (scope, addr)
        payload = dict(
            version=d["revision"],
            status="confirmed",
            build_graph=True,
            facts=[
                dict(key=f["key"], value=f["value"], ref=f["ref"], state="confirmed")
                for f in d["facts"]
            ],
        )
        c.post(addr + "/review", json=payload).raise_for_status()
    return files
