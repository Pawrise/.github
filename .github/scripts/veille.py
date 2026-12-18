#!/usr/bin/env python3
"""Veille sécurité et qualité de l'organisation, postée sur Discord.

- quotidien : seulement s'il y a du nouveau depuis 24 h (failles graves,
  PR Dependabot, Quality Gate qui change de couleur). Rien sinon.
- hebdo (lundi) : l'état complet, avec les nouveautés de la semaine.

Aucune dépendance : bibliothèque standard Python uniquement.
"""
import datetime as dt
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

ORG = os.environ.get("ORG", "Pawrise")
SONAR_ORG = os.environ.get("SONAR_ORG", "pawrise")
ALERTS_TOKEN = os.environ.get("DEPENDABOT_TOKEN", "")
GH_TOKEN = os.environ.get("GITHUB_TOKEN", "") or ALERTS_TOKEN
WEBHOOK = os.environ.get("DISCORD_WEBHOOK_URL", "")
DRY_RUN = os.environ.get("DRY_RUN", "false") == "true"
NOW = dt.datetime.now(dt.timezone.utc)
MODE = os.environ.get("MODE", "auto")
if MODE == "auto":
    MODE = "hebdo" if NOW.weekday() == 0 else "quotidien"
SINCE = NOW - dt.timedelta(days=7 if MODE == "hebdo" else 1)

SEVERITES = ["critical", "high", "medium", "low"]
GRAVES = {"critical", "high"}
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]


def get(url, token=None):
    """GET JSON. Renvoie (données, en-tête Link)."""
    req = urllib.request.Request(url, headers={"User-Agent": "pawrise-veille", "Accept": "application/json"})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
        req.add_header("Accept", "application/vnd.github+json")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r), r.headers.get("Link", "")


def gh_all(path, token):
    """Toutes les pages d'une liste de l'API GitHub."""
    url, out = f"https://api.github.com{path}", []
    while url:
        data, link = get(url, token)
        out += data
        m = re.search(r'<([^>]+)>;\s*rel="next"', link)
        url = m.group(1) if m else None
    return out


def short(repo):
    return repo.removeprefix("pawrise-")


def date(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


# ---- Dependabot : failles ouvertes ---------------------------------------
def failles():
    """Renvoie (liste, None) ou (None, raison). Ne fait jamais échouer la veille."""
    if not ALERTS_TOKEN:
        return None, "jeton DEPENDABOT_READ_TOKEN absent"
    try:
        rows = gh_all(f"/orgs/{ORG}/dependabot/alerts?state=open&per_page=100", ALERTS_TOKEN)
    except urllib.error.HTTPError as e:
        print(f"::warning::Alertes Dependabot de l'organisation refusées ({e.code}) : essai dépôt par dépôt.")
        rows, refus = [], 0
        repos = gh_all(f"/orgs/{ORG}/repos?per_page=100", GH_TOKEN)
        for repo in repos:
            if repo.get("archived"):
                continue
            try:
                rows += gh_all(f"/repos/{ORG}/{repo['name']}/dependabot/alerts?state=open&per_page=100",
                               ALERTS_TOKEN)
            except urllib.error.HTTPError:
                refus += 1
        if refus == len([r for r in repos if not r.get("archived")]):
            return None, (f"jeton refusé par GitHub ({e.code}) : vérifier qu'il vise l'organisation "
                          f"et qu'il est approuvé")
    return [{
        "repo": short(a["repository"]["name"]),
        "sev": a["security_advisory"]["severity"],
        "pkg": a["dependency"]["package"]["name"],
        "id": a["security_advisory"].get("cve_id") or a["security_advisory"]["ghsa_id"],
        "fix": (a.get("security_vulnerability") or {}).get("first_patched_version") or {},
        "url": a["html_url"],
        "new": date(a["created_at"]) >= SINCE,
    } for a in rows], None


# ---- Dependabot : PR ouvertes par le bot ---------------------------------
def prs_dependabot():
    q = f"org:{ORG} is:pr is:open author:app/dependabot"
    url = "https://api.github.com/search/issues?per_page=100&q=" + urllib.parse.quote(q)
    data, _ = get(url, GH_TOKEN)
    items = [{"repo": short(i["repository_url"].rsplit("/", 1)[1]), "new": date(i["created_at"]) >= SINCE}
             for i in data["items"]]
    return data["total_count"], items


# ---- SonarQube Cloud (projets publics : pas de jeton) ---------------------
def sonar():
    base = "https://sonarcloud.io/api"
    projets, _ = get(f"{base}/components/search_projects?organization={SONAR_ORG}&ps=100")
    out = []
    for p in projets["components"]:
        k = p["key"]
        st, _ = get(f"{base}/qualitygates/project_status?projectKey={k}")
        mes, _ = get(f"{base}/measures/component?component={k}&metricKeys=coverage,ncloc")
        m = {x["metric"]: x.get("value") for x in mes["component"].get("measures", [])}
        ev, _ = get(f"{base}/project_analyses/search?project={k}&category=QUALITY_GATE"
                    f"&from={SINCE.date().isoformat()}")
        change = any(date(a["date"]) >= SINCE for a in ev.get("analyses", []) if a.get("events"))
        out.append({"repo": short(p["name"]), "key": k, "gate": st["projectStatus"]["status"],
                    "cov": m.get("coverage"), "loc": m.get("ncloc"), "change": change})
    return out


GATE = {"OK": "✅ verte", "ERROR": "❌ rouge", "NONE": "⚪ pas encore calculée"}


def lien(url):
    return f"<{url}>"  # les chevrons évitent l'aperçu Discord


def faille_ligne(f):
    fix = f" → corrigé en {f['fix']['identifier']}" if f["fix"].get("identifier") else " (pas encore de correctif)"
    return f"- `{f['repo']}` · **{f['sev']}** · {f['pkg']}{fix} · {f['id']} {lien(f['url'])}"


def lignes_failles(fs, maxi=10):
    """Les plus graves d'abord, au plus `maxi` lignes."""
    fs = sorted(fs, key=lambda f: (SEVERITES.index(f["sev"]), f["repo"], f["pkg"]))
    out = [faille_ligne(f) for f in fs[:maxi]]
    if len(fs) > maxi:
        out.append(f"- … et {len(fs) - maxi} autres, dans l'onglet Security de chaque dépôt")
    return out


def par_repo(items):
    c = {}
    for i in items:
        c[i["repo"]] = c.get(i["repo"], 0) + 1
    return ", ".join(f"{r} {n}" for r, n in sorted(c.items(), key=lambda x: -x[1]))


def message():
    jour = f"{JOURS[NOW.weekday()]} {NOW:%d/%m}"
    F, raison = failles()
    total_pr, prs = prs_dependabot()
    S = sonar()
    out = []

    if MODE == "quotidien":
        if F is None:
            print(f"::warning::Failles Dependabot ignorées : {raison}.")
        nouvelles = [f for f in (F or []) if f["new"] and f["sev"] in GRAVES]
        new_prs = [p for p in prs if p["new"]]
        gates = [s for s in S if s["change"]]
        if not (nouvelles or new_prs or gates):
            return None
        out.append(f"**Veille Pawrise · {jour}** (dernières 24 h)")
        if nouvelles:
            out.append(f"**Nouvelles failles graves : {len(nouvelles)}**")
            out += lignes_failles(nouvelles)
        if new_prs:
            out.append(f"**Nouvelles PR Dependabot : {len(new_prs)}** ({par_repo(new_prs)})")
        if gates:
            out.append("**Quality Gate qui a changé**")
            out += [f"- `{s['repo']}` est maintenant {GATE.get(s['gate'], s['gate'])} "
                    f"{lien('https://sonarcloud.io/project/overview?id=' + s['key'])}" for s in gates]
    else:
        out.append(f"**Point hebdo Pawrise · {jour}**")
        if F is None:
            out.append(f"**Failles Dependabot** : section ignorée, {raison}.")
        else:
            n = {s: sum(f["sev"] == s for f in F) for s in SEVERITES}
            detail = ", ".join(f"{v} {s}" for s, v in n.items() if v)
            out.append(f"**Failles ouvertes : {len(F)}**" + (f" ({detail})" if detail else ""))
            for repo in sorted({f["repo"] for f in F}):
                fs = [f for f in F if f["repo"] == repo]
                d = ", ".join(f"{sum(f['sev'] == s for f in fs)} {s}" for s in SEVERITES
                              if any(f["sev"] == s for f in fs))
                out.append(f"- `{repo}` : {d}")
            graves = [f for f in F if f["new"] and f["sev"] in GRAVES]
            if graves:
                out.append(f"**Dont nouvelles et graves cette semaine : {len(graves)}**")
                out += lignes_failles(graves)
        new_prs = [p for p in prs if p["new"]]
        out.append(f"**PR Dependabot ouvertes : {total_pr}** ({par_repo(prs)})"
                   + (f", dont {len(new_prs)} cette semaine" if new_prs else ""))
        out.append("**SonarQube**")
        for s in sorted(S, key=lambda s: s["repo"]):
            cov = f"{s['cov']} %" if s["cov"] else "non mesurée"
            out.append(f"- `{s['repo']}` · Quality Gate {GATE.get(s['gate'], s['gate'])} · couverture {cov}"
                       + (f" · {int(s['loc']):,} lignes".replace(",", " ") if s["loc"] else ""))
    return "\n".join(out)


def envoyer(texte):
    """Discord limite un message à 2000 caractères : on coupe par lignes."""
    bloc, blocs = "", []
    for ligne in texte.split("\n"):
        if len(bloc) + len(ligne) + 1 > 1900:
            blocs.append(bloc)
            bloc = ""
        bloc += ligne + "\n"
    blocs.append(bloc)
    for b in blocs:
        body = json.dumps({"content": b, "allowed_mentions": {"parse": []}}).encode()
        req = urllib.request.Request(WEBHOOK, data=body, method="POST",
                                     headers={"Content-Type": "application/json", "User-Agent": "pawrise-veille"})
        urllib.request.urlopen(req, timeout=30).close()


def main():
    try:
        texte = message()
    except urllib.error.HTTPError as e:
        print(f"::error::Appel d'API refusé : {e.code} {e.url}")
        return 1
    if texte is None:
        print(f"Mode {MODE} : rien de nouveau, aucun message envoyé.")
        return 0
    print(texte)
    if DRY_RUN:
        print("::notice::Essai à blanc : message affiché, pas envoyé.")
    elif not WEBHOOK:
        print("::warning::DISCORD_WEBHOOK_URL absent : message non envoyé.")
    else:
        envoyer(texte)
    return 0


if __name__ == "__main__":
    sys.exit(main())
