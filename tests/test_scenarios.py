"""
Tests de bout en bout des scénarios context-aware et d'auto-adaptation.

Lance deux agents sur des ports de test (5101 et 5102) avec une COPIE de l'ontologie
et un profil utilisateur temporaire, puis vérifie chaque comportement attendu.

    python tests/test_scenarios.py
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import requests
from owlready2 import World

RACINE = Path(__file__).resolve().parent.parent
CTX, SRV = "http://127.0.0.1:5101", "http://127.0.0.1:5102"
resultats = []


def poster(url, corps):
    requests.post(url, json=corps, timeout=3).raise_for_status()


def etat(url):
    return requests.get(url + "/api/etat", timeout=3).json()


def attendre(description, condition, delai=20):
    """Attend qu'une condition (fonction sans argument) devienne vraie."""
    fin = time.time() + delai
    derniere = None
    while time.time() < fin:
        try:
            derniere = condition()
            if derniere:
                resultats.append(("OK", description))
                print(f"  [OK]    {description}")
                return True
        except (requests.RequestException, KeyError, TypeError):
            pass
        time.sleep(0.3)
    resultats.append(("ÉCHEC", description))
    print(f"  [ÉCHEC] {description}")
    try:  # diagnostic : état des deux agents au moment de l'échec
        c, v = etat(CTX), etat(SRV)
        print(f"          widget 1 : mode={c['mode']}, pertes={c['reseau']['perte_observee']} %, "
              f"latence={c['reseau']['latence_observee']} ms, échecs={c['reseau']['echecs_consecutifs']}, "
              f"politiques={c['symptomes']}")
        print(f"          widget 2 : mode={v['mode_service']}, haute_precision={v['haute_precision']}, "
              f"situation={v['services']['situation']}")
    except requests.RequestException:
        pass
    return False


def capteurs(**valeurs):
    poster(CTX + "/api/capteurs", valeurs)


def base():
    """Contexte de départ neutre et stable."""
    capteurs(presence="true", agenda="aucun", niveau_sonore=35, heure=10, temperature=23.0,
             temperature_ext=23.0, luminosite=250, batterie=100, decharge_auto="false",
             perte_reseau=0, latence_reseau=0)


def main():
    dossier = Path(tempfile.mkdtemp())
    onto = dossier / "salle_intelligente.owl"
    shutil.copy(RACINE / "ontologie" / "salle_intelligente.owl", onto)
    profil = dossier / "profil.json"

    journaux = [dossier / "agent_contexte.log", dossier / "agent_services.log"]
    sorties = [open(j, "w", encoding="utf-8") for j in journaux]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    procs = [
        subprocess.Popen([sys.executable, "-m", "agents.agent_contexte", "--port", "5101",
                          "--pair", SRV, "--ontologie", str(onto)], cwd=RACINE,
                         stdout=sorties[0], stderr=subprocess.STDOUT, env=env),
        subprocess.Popen([sys.executable, "-m", "agents.agent_services", "--port", "5102",
                          "--pair", CTX, "--ontologie", str(onto), "--profil", str(profil)],
                         cwd=RACINE, stdout=sorties[1], stderr=subprocess.STDOUT, env=env),
    ]
    try:
        if not attendre("les deux agents démarrent", lambda: etat(CTX) and etat(SRV), delai=40):
            for p, s_, j in zip(procs, sorties, journaux):
                s_.flush()
                print(f"\n--- {j.name} (code de sortie : {p.poll()}) ---")
                print(j.read_text(encoding="utf-8", errors="replace")[-3000:])
            return
        base()

        print("\n1. Prise en compte du contexte : situations et services")
        attendre("situation Disponible transmise au widget 2",
                 lambda: etat(SRV)["services"]["situation"] == "Disponible")
        capteurs(presence="false")
        attendre("absence -> Absent, lampe 0 %, climatisation en veille éco",
                 lambda: (s := etat(SRV)["services"])["situation"] == "Absent"
                 and s["lampe"] == 0 and s["climatisation"] == "Veille éco")
        capteurs(presence="true", agenda="reunion")
        attendre("réunion -> Reunion, notifications silencieuses",
                 lambda: etat(SRV)["services"]["notifications"] == "Silencieux")
        capteurs(agenda="aucun", heure=23)
        attendre("23 h -> Repos, éclairage tamisé",
                 lambda: (s := etat(SRV)["services"])["situation"] == "Repos" and s["lampe"] == 0)
        capteurs(heure=10, luminosite=100)
        attendre("peu de lumière naturelle -> lampe à 67 %",
                 lambda: etat(SRV)["services"]["lampe"] == 67)
        capteurs(luminosite=250)

        print("\n2. Service non intrusif : notifications différées")
        capteurs(agenda="travail", niveau_sonore=40)
        attendre("travail au calme -> Concentration",
                 lambda: etat(SRV)["services"]["situation"] == "Concentration")
        poster(SRV + "/api/notification", {"texte": "message normal", "urgente": False})
        poster(SRV + "/api/notification", {"texte": "message urgent", "urgente": True})
        attendre("message normal mis en attente, message urgent livré",
                 lambda: len((s := etat(SRV))["notifications_en_attente"]) == 1
                 and s["notifications_livrees"][0]["texte"] == "message urgent")
        capteurs(agenda="aucun")
        attendre("retour à Disponible -> message différé livré en résumé",
                 lambda: not (s := etat(SRV))["notifications_en_attente"]
                 and s["notifications_livrees"][0]["livraison"].startswith("résumé"))

        print("\n3. Auto-adaptation de la communication (Agent Contexte)")
        capteurs(batterie=10)
        attendre("batterie 10 % -> ModeEconomie", lambda: etat(CTX)["mode"] == "ModeEconomie")
        capteurs(batterie=100)
        attendre("batterie 100 % -> ModeNormal", lambda: etat(CTX)["mode"] == "ModeNormal")
        capteurs(perte_reseau=70)
        attendre("70 % de pertes -> ModeDegrade (lots de 3 messages)",
                 lambda: etat(CTX)["mode"] == "ModeDegrade", delai=40)
        capteurs(perte_reseau=0)
        attendre("réseau rétabli -> ModeNormal", lambda: etat(CTX)["mode"] == "ModeNormal", delai=40)

        print("\n4. Panne du widget 2 : store-and-forward et mode autonome")
        poster(SRV + "/api/panne", {"en_panne": True})
        attendre("pair injoignable -> ModeDeconnecte avec contextes en attente",
                 lambda: (s := etat(CTX))["mode"] == "ModeDeconnecte" and s["tampon"] > 0)
        attendre("widget 2 sans nouvelles -> mode Autonome, climatisation en sécurité",
                 lambda: (s := etat(SRV))["mode_service"] == "Autonome"
                 and s["services"]["climatisation"] == "Arrêt (sécurité)", delai=20)
        poster(SRV + "/api/panne", {"en_panne": False})
        attendre("reconnexion -> contextes en attente renvoyés et reçus",
                 lambda: etat(CTX)["tampon"] == 0 and etat(SRV)["historique_recu"] > 0, delai=20)
        attendre("widget 2 de nouveau Connecte",
                 lambda: etat(SRV)["mode_service"] == "Connecte")
        attendre("Agent Contexte revenu en ModeNormal",
                 lambda: etat(CTX)["mode"] == "ModeNormal", delai=40)

        print("\n5. Coopération entre agents : négociation REQUEST / AGREE / REFUSE")
        capteurs(temperature=23.4, temperature_ext=23.4)
        attendre("température proche d'un seuil -> REQUEST puis AGREE -> ModeHautePrecision",
                 lambda: etat(CTX)["mode"] == "ModeHautePrecision"
                 and etat(SRV)["haute_precision"] == "active")
        capteurs(batterie=25)
        attendre("batterie 25 % -> l'Agent Contexte abandonne, le widget 2 le détecte puis essuie un REFUSE",
                 lambda: etat(SRV)["haute_precision"] == "refusee" and etat(CTX)["mode"] == "ModeNormal")
        capteurs(batterie=100)
        attendre("batterie rechargée -> nouvelle demande acceptée (après 15 s)",
                 lambda: etat(SRV)["haute_precision"] == "active", delai=30)
        capteurs(temperature=23.0, temperature_ext=23.0)
        attendre("température revenue loin du seuil -> CANCEL -> ModeNormal",
                 lambda: etat(CTX)["mode"] == "ModeNormal"
                 and etat(SRV)["haute_precision"] == "inactive")
        capteurs(batterie=25, temperature=23.4, temperature_ext=23.4)
        attendre("batterie 25 % -> la demande est refusée (REFUSE)",
                 lambda: etat(SRV)["haute_precision"] == "refusee")
        capteurs(batterie=100, temperature=23.0, temperature_ext=23.0)

        print("\n6. Apprentissage des préférences de l'utilisateur")
        attendre("situation Disponible", lambda: etat(SRV)["services"]["situation"] == "Disponible")
        poster(SRV + "/api/consigne", {"delta": 0.5})
        attendre("correction +0,5 °C appliquée tout de suite (23,5 °C)",
                 lambda: etat(SRV)["services"]["consigne"] == 23.5)
        attendre("préférence apprise : 0,7 x 23 + 0,3 x 23,5 = 23,15 °C",
                 lambda: etat(SRV)["preferences"]["Disponible"] == 23.15)

        print("\n7. Connaissance modifiable à chaud (comme dans Protégé)")
        monde = World()
        with open(onto, "rb") as f:
            o = monde.get_ontology("http://example.org/salle_intelligente.owl#").load(fileobj=f)
        o.P_BatterieFaible.seuil = 50.0
        o.save(file=str(onto), format="rdfxml")
        monde.close()
        capteurs(batterie=40)
        attendre("seuil batterie passé de 20 à 50 % dans l'ontologie -> 40 % déclenche ModeEconomie",
                 lambda: etat(CTX)["mode"] == "ModeEconomie")
    finally:
        for p in procs:
            p.terminate()
        for p in procs:
            p.wait(timeout=10)
        for s_ in sorties:
            s_.close()
        shutil.rmtree(dossier, ignore_errors=True)

    ok = sum(1 for r, _ in resultats if r == "OK")
    print(f"\nBilan : {ok}/{len(resultats)} vérifications réussies")
    sys.exit(0 if ok == len(resultats) else 1)


if __name__ == "__main__":
    main()