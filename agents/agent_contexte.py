"""
Widget n°1 : AGENT CONTEXTE  (http://localhost:5001)

Rôle :
  1. Acquérir le contexte (capteurs simulés réglables dans le widget).
  2. Interpréter le contexte : déduire la situation de l'utilisateur grâce aux
     règles de l'ontologie (Absent, Concentration, Réunion, Repos, Disponible).
  3. Diffuser le contexte à l'Agent Services par messages ACL (INFORM).
  4. S'auto-adapter (boucle MAPE-K) : adapter sa façon de communiquer selon
     la batterie, la qualité du réseau et la disponibilité de l'autre agent.

Lancement :  python -m agents.agent_contexte --port 5001 --pair http://127.0.0.1:5002
"""
import argparse
import time
from collections import deque
from datetime import datetime
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory

from agents.communication import Canal, creer_message, resumer
from agents.connaissance import BaseConnaissances
from agents.mapek import BoucleMAPEK

NOM = "agentContexte"
DOSSIER_WEB = Path(__file__).resolve().parent.parent / "web"
TAILLE_MAX_TAMPON = 200


class AgentContexte(BoucleMAPEK):
    def __init__(self, url_pair, connaissances):
        super().__init__(NOM, connaissances, periode=0.25)
        self.canal = Canal(url_pair)

        # Capteurs simulés (modifiables depuis le widget)
        self.capteurs = {
            "presence": True,
            "agenda": "aucun",            # aucun | travail | reunion
            "niveau_sonore": 35.0,        # dB
            "heure": datetime.now().hour,
            "temperature": 26.0,          # °C intérieure (évolue selon la clim)
            "temperature_ext": 30.0,      # °C extérieure
            "luminosite": 250.0,          # lux de lumière naturelle
            "batterie": 100.0,            # %
            "decharge_auto": True,
        }
        self.etat_actionneurs = {"climatisation": "Arrêt"}  # reçu de l'Agent Services
        self.date_actionneurs = 0.0

        # Contexte interprété
        self.situation, self.regle = "Disponible", "aucune"

        # État de la communication (géré par MAPE-K)
        self.mode = "ModeNormal"
        self.params_mode = self.k.modes[self.mode]
        self.haute_precision_demandee = False
        self.echecs_consecutifs = 0
        self.tampon = deque(maxlen=TAILLE_MAX_TAMPON)   # stockage si pair injoignable
        self.lot = []                                   # regroupement en mode dégradé
        self.dernier_envoi = 0.0
        self.dernier_contexte_envoye = None
        self.derniere_simulation = time.time()
        self.messages_recus = deque(maxlen=40)
        self.symptomes = []

    # =================================================================== MONITOR
    def surveiller(self):
        self._simuler_physique()
        c = self.capteurs
        # Interprétation du contexte : contexte bas niveau -> situation
        self.situation, self.regle = self.k.inferer_situation(c)
        indicateurs = {
            "batterie": c["batterie"],
            "perte_reseau": self.canal.perte_observee,
            "latence": self.canal.latence_observee,
            "echecs_consecutifs": self.echecs_consecutifs,
        }
        return indicateurs

    def _simuler_physique(self):
        """Évolution simple de la température intérieure (pièce + climatisation)."""
        maintenant = time.time()
        dt = min(maintenant - self.derniere_simulation, 2.0)
        self.derniere_simulation = maintenant
        c = self.capteurs
        # Sans nouvelles de l'Agent Services depuis 10 s (il envoie son état au moins
        # toutes les 5 s), on considère que la climatisation est à l'arrêt.
        clim = self.etat_actionneurs.get("climatisation")
        if maintenant - self.date_actionneurs > 10:
            clim = "Arrêt"
        effet = {"Refroidissement": -0.15, "Chauffage": 0.15}.get(clim, 0.0)
        c["temperature"] += dt * (0.01 * (c["temperature_ext"] - c["temperature"]) + effet)

    # =================================================================== ANALYZE
    def analyser(self, indicateurs):
        declenchees = self.k.politiques_declenchees(indicateurs)
        self.indicateurs = indicateurs
        return {"politiques": declenchees,
                "haute_precision": self.haute_precision_demandee}

    # ====================================================================== PLAN
    def planifier(self, symptomes):
        politiques = symptomes["politiques"]
        self.symptomes = [p["nom"] for p in politiques]
        if politiques:
            cible, raison = politiques[0]["mode"], politiques[0]["nom"]
        elif symptomes["haute_precision"]:
            cible, raison = "ModeHautePrecision", "demande de l'Agent Services acceptée"
        else:
            cible, raison = "ModeNormal", "aucune politique déclenchée"

        # La haute précision coûte de l'énergie : on l'abandonne si la batterie baisse
        seuil_bat = self.k.parametres["batterieMinHautePrecision"]
        if self.haute_precision_demandee and self.capteurs["batterie"] < seuil_bat:
            self.haute_precision_demandee = False
            self.tracer("P", f"haute précision abandonnée : batterie < {seuil_bat:.0f} %")
        return {"mode": cible, "raison": raison}

    # =================================================================== EXECUTE
    def executer(self, plan):
        with self.verrou:
            if plan["mode"] != self.mode:
                self.tracer("E", f"{self.mode} → {plan['mode']} ({plan['raison']})")
                self.mode = plan["mode"]
            self.params_mode = self.k.modes[self.mode]
            message = self._preparer_envoi()
        if message is not None:
            self._envoyer(*message)

    # ------------------------------------------------------- logique d'envoi
    def _photo_contexte(self):
        c = self.capteurs
        return {
            "situation": self.situation,
            "regle": self.regle,
            "mesures": {k: c[k] for k in ("presence", "agenda", "niveau_sonore", "heure",
                                          "temperature", "luminosite", "batterie")},
            "mode_communication": self.mode,
            "haute_precision_acceptee": self.haute_precision_demandee,
            "horodatage": time.time(),
        }

    def _preparer_envoi(self):
        """Décide s'il faut envoyer maintenant et quoi. Renvoie (contenu, éléments) ou None."""
        p = self.params_mode
        maintenant = time.time()
        photo = self._photo_contexte()
        precedent = self.dernier_contexte_envoye
        changement_situation = precedent is None or precedent["situation"] != photo["situation"]

        if self.mode == "ModeDeconnecte":
            # On garde le contexte en local et on sonde le pair à intervalle régulier
            if maintenant - self.dernier_envoi < p["intervalle"]:
                return None
            self.dernier_envoi = maintenant
            elements, self.lot = self.lot + [photo], []
            return {"type": "contexte", **photo}, elements

        # Un changement de situation est un événement important : envoi immédiat
        if not changement_situation and maintenant - self.dernier_envoi < p["intervalle"]:
            return None
        self.dernier_envoi = maintenant

        # Mode économie : on n'envoie que si la valeur a vraiment changé
        if p["seuil_variation"] > 0 and not changement_situation and precedent:
            ecart = abs(photo["mesures"]["temperature"] - precedent["mesures"]["temperature"])
            if ecart < p["seuil_variation"]:
                return None

        self.lot.append(photo)
        if len(self.lot) < p["taille_lot"] and not changement_situation:
            return None  # mode dégradé : on attend d'avoir un lot complet
        elements, self.lot = self.lot, []
        if len(elements) == 1:
            return {"type": "contexte", **elements[0]}, elements
        return {"type": "lot_contexte", "elements": elements}, elements

    def _envoyer(self, contenu, elements):
        msg = creer_message("INFORM", NOM, "agentServices", contenu)
        if self.capteurs["decharge_auto"]:
            self.capteurs["batterie"] = max(0.0, self.capteurs["batterie"] - 0.05)
        ok, _, _ = self.canal.envoyer(msg, tentatives=self.params_mode["tentatives"])
        with self.verrou:
            if ok:
                self.dernier_contexte_envoye = elements[-1]
                if self.echecs_consecutifs >= 3:
                    self.tracer("M", "pair de nouveau joignable")
                    self.canal.oublier_mesures()  # nouvelle mesure de la qualité du lien
                self.echecs_consecutifs = 0
            else:
                self.echecs_consecutifs += 1
                self.tampon.extend(elements)
                if self.echecs_consecutifs == 3:
                    self.tracer("M", "3 échecs consécutifs : pair injoignable")
                return
            a_vider = list(self.tampon)
            self.tampon.clear()
        if a_vider:
            # Store-and-forward : on renvoie l'historique mis en attente
            hist = creer_message("INFORM", NOM, "agentServices",
                                 {"type": "lot_contexte", "historique": True, "elements": a_vider})
            if self.canal.envoyer(hist, tentatives=2)[0]:
                self.tracer("E", f"{len(a_vider)} contextes en attente renvoyés")
            else:
                with self.verrou:
                    self.tampon.extendleft(reversed(a_vider))

    # ------------------------------------------------------ réception ACL
    def recevoir(self, msg):
        perf, contenu = msg["performative"], msg["content"]
        self.messages_recus.appendleft({"heure": time.strftime("%H:%M:%S"), "sens": "←",
                                        "performative": perf, "resume": resumer(contenu),
                                        "statut": "reçu"})
        with self.verrou:
            if perf == "INFORM" and contenu.get("type") == "etat_actionneurs":
                self.etat_actionneurs = contenu
                self.date_actionneurs = time.time()
                return None
            if perf == "REQUEST" and contenu.get("action") == "haute_precision":
                seuil_bat = self.k.parametres["batterieMinHautePrecision"]
                if self.capteurs["batterie"] >= seuil_bat:
                    self.haute_precision_demandee = True
                    self.tracer("A", "demande de haute précision acceptée")
                    rep = creer_message("AGREE", NOM, msg["sender"],
                                        {"action": "haute_precision"}, msg["reply_with"])
                else:
                    self.tracer("A", "demande de haute précision refusée : batterie faible")
                    rep = creer_message("REFUSE", NOM, msg["sender"],
                                        {"action": "haute_precision",
                                         "raison": f"batterie {self.capteurs['batterie']:.0f} %"},
                                        msg["reply_with"])
            elif perf == "CANCEL" and contenu.get("action") == "haute_precision":
                self.haute_precision_demandee = False
                self.tracer("A", "haute précision annulée par l'Agent Services")
                rep = creer_message("AGREE", NOM, msg["sender"], {"action": "annulation"},
                                    msg["reply_with"])
            else:
                return None
        self.messages_recus.appendleft({"heure": time.strftime("%H:%M:%S"), "sens": "→",
                                        "performative": rep["performative"],
                                        "resume": resumer(rep["content"]), "statut": "réponse"})
        return rep

    # ------------------------------------------------------ état pour le widget
    def etat(self):
        with self.verrou:
            journal_acl = sorted(list(self.canal.journal) + list(self.messages_recus),
                                 key=lambda e: e["heure"], reverse=True)[:30]
            return {
                "agent": NOM,
                "capteurs": dict(self.capteurs),
                "situation": self.situation,
                "regle": self.regle,
                "description_situation": self.k.situations[self.situation]["description"],
                "mode": self.mode,
                "description_mode": self.params_mode["description"],
                "params_mode": self.params_mode,
                "symptomes": self.symptomes,
                "haute_precision_demandee": self.haute_precision_demandee,
                "reseau": {"perte_simulee": self.canal.perte_pct,
                           "latence_simulee": self.canal.latence_ms,
                           "perte_observee": round(self.canal.perte_observee, 1),
                           "latence_observee": round(self.canal.latence_observee, 1),
                           "echecs_consecutifs": self.echecs_consecutifs},
                "tampon": len(self.tampon),
                "etat_actionneurs": self.etat_actionneurs,
                "journal_mapek": list(self.journal_mapek),
                "journal_acl": journal_acl,
            }


def creer_application(agent):
    app = Flask(__name__)

    @app.get("/")
    def widget():
        return send_from_directory(DOSSIER_WEB, "widget_contexte.html")

    @app.get("/style.css")
    def style():
        return send_from_directory(DOSSIER_WEB, "style.css")

    @app.get("/tableau")
    def tableau():
        return send_from_directory(DOSSIER_WEB, "tableau.html")

    @app.get("/api/etat")
    def api_etat():
        return jsonify(agent.etat())

    @app.post("/api/capteurs")
    def api_capteurs():
        donnees = request.get_json(force=True)
        with agent.verrou:
            for cle, valeur in donnees.items():
                if cle in agent.capteurs:
                    actuel = agent.capteurs[cle]
                    if isinstance(actuel, bool):
                        agent.capteurs[cle] = valeur in (True, 1, "1", "true", "on")
                    else:
                        agent.capteurs[cle] = type(actuel)(valeur)
                elif cle == "perte_reseau":
                    agent.canal.perte_pct = float(valeur)
                elif cle == "latence_reseau":
                    agent.canal.latence_ms = float(valeur)
        return jsonify({"ok": True})

    @app.post("/acl")
    def acl():
        reponse = agent.recevoir(request.get_json(force=True))
        return jsonify(reponse or {"statut": "reçu"})

    return app


def main():
    parser = argparse.ArgumentParser(description="Agent Contexte (widget n°1)")
    parser.add_argument("--port", type=int, default=5001)
    parser.add_argument("--pair", default="http://127.0.0.1:5002",
                        help="adresse de l'Agent Services")
    parser.add_argument("--ontologie", default=None, help="fichier .owl à utiliser")
    args = parser.parse_args()
    k = BaseConnaissances(args.ontologie) if args.ontologie else BaseConnaissances()
    agent = AgentContexte(args.pair, k)
    agent.demarrer()
    print(f"Agent Contexte : http://localhost:{args.port}  (tableau : /tableau)")
    creer_application(agent).run(host="0.0.0.0", port=args.port, threaded=True)


if __name__ == "__main__":
    main()