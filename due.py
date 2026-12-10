"""Due dates for board cards.

GitHub issues have no due date of their own. Gearsupply keeps it on the org
board #1 ("GS Project"), in its "Target date" field — the same place Hub Boards
(Gearsupply-com/hub-boards, lib/github-write.ts) reads and writes it. Setting a
date on an issue that isn't on that board adds it to the board first.
"""
import json
import shutil
import subprocess
import threading
import time

ORG = "Gearsupply-com"
PROJECT_NUMBER = 1
DUE_FIELD = "Target date"

_GH = shutil.which("gh") or "/opt/homebrew/bin/gh"
_lock = threading.Lock()
_cache = {"at": 0.0, "map": {}, "project": None, "field": None, "error": ""}
_TTL = 60


def _gql(query: str, **vars_) -> dict:
    args = [_GH, "api", "graphql", "-f", f"query={query}"]
    for k, v in vars_.items():
        args += ["-F" if isinstance(v, int) else "-f", f"{k}={v}"]
    r = subprocess.run(args, capture_output=True, text=True, timeout=40)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[:300] or "gh api failed")
    data = json.loads(r.stdout or "{}")
    if data.get("errors"):
        raise RuntimeError(data["errors"][0].get("message", "graphql error")[:300])
    return data.get("data") or {}


def _refresh() -> None:
    """Read every item on the board: {(repo, number): "YYYY-MM-DD"}."""
    q = """query($org:String!,$num:Int!,$after:String){organization(login:$org){projectV2(number:$num){
      id field(name:"%s"){... on ProjectV2Field{id}}
      items(first:100,after:$after){pageInfo{hasNextPage endCursor} nodes{
        content{... on Issue{number repository{nameWithOwner}}}
        due:fieldValueByName(name:"%s"){... on ProjectV2ItemFieldDateValue{date}}}}}}}""" % (DUE_FIELD, DUE_FIELD)
    out, after = {}, None
    for _ in range(20):
        kw = {"org": ORG, "num": PROJECT_NUMBER}
        if after:
            kw["after"] = after
        p = _gql(q, **kw)["organization"]["projectV2"]
        _cache["project"] = p["id"]
        _cache["field"] = (p.get("field") or {}).get("id")
        for n in p["items"]["nodes"]:
            c, d = n.get("content") or {}, n.get("due") or {}
            if c.get("number") and d.get("date"):
                out[(c["repository"]["nameWithOwner"], c["number"])] = d["date"]
        if not p["items"]["pageInfo"]["hasNextPage"]:
            break
        after = p["items"]["pageInfo"]["endCursor"]
    _cache["map"] = out


def refresh(force: bool = False) -> None:
    with _lock:
        if not force and time.time() - _cache["at"] < _TTL:
            return
        try:
            _refresh()
            _cache["error"] = ""
        except Exception as e:
            _cache["error"] = str(e)
        _cache["at"] = time.time()


def due_for(repo: str, number: int) -> str:
    return _cache["map"].get((repo, number), "")


def set_due(repo: str, number: int, date: str) -> dict:
    """date "YYYY-MM-DD" sets it; "" clears it."""
    try:
        if not _cache["project"] or not _cache["field"]:
            refresh(force=True)
        if not _cache["field"]:
            return {"error": f'the "{DUE_FIELD}" field is missing on board #{PROJECT_NUMBER}'}
        owner, name = repo.split("/", 1)
        node = _gql("""query($o:String!,$n:String!,$num:Int!){repository(owner:$o,name:$n){issue(number:$num){id}}}""",
                    o=owner, n=name, num=int(number))["repository"]["issue"]["id"]
        # Adding is idempotent: an issue already on the board returns its existing item.
        item = _gql("""mutation($p:ID!,$c:ID!){addProjectV2ItemById(input:{projectId:$p,contentId:$c}){item{id}}}""",
                    p=_cache["project"], c=node)["addProjectV2ItemById"]["item"]["id"]
        if date:
            _gql("""mutation($p:ID!,$i:ID!,$f:ID!,$d:Date!){updateProjectV2ItemFieldValue(input:{projectId:$p,itemId:$i,fieldId:$f,value:{date:$d}}){projectV2Item{id}}}""",
                 p=_cache["project"], i=item, f=_cache["field"], d=date)
        else:
            _gql("""mutation($p:ID!,$i:ID!,$f:ID!){clearProjectV2ItemFieldValue(input:{projectId:$p,itemId:$i,fieldId:$f}){projectV2Item{id}}}""",
                 p=_cache["project"], i=item, f=_cache["field"])
        if date:
            _cache["map"][(repo, int(number))] = date
        else:
            _cache["map"].pop((repo, int(number)), None)
        return {"ok": True}
    except Exception as e:
        return {"error": str(e)}
