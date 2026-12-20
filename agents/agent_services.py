"""
Widget n°2 : AGENT SERVICES  (http://localhost:5002)

Rôle : rendre des services à l'utilisateur de manière NON INTRUSIVE, c'est-à-dire
sans qu'il ait à demander quoi que ce soit, à partir du contexte reçu de l'Agent Contexte :
  - S1 Confort thermique   : chauffage / climatisation selon la consigne de la situation
  - S2 Éclairage adaptatif : lampe complétant la lumière naturelle
  - S3 Notifications discrètes : différées pendant la concentration ou une réunion,
       livrées en résumé quand l'utilisateur redevient disponible
  - S4 Économie d'énergie  : mise en veille quand la salle est vide

Auto-adaptation (boucle MAPE-K) :
  - perte de contact avec l'Agent Contexte  -> mode autonome (sécurité)
  - température proche d'un seuil de décision -> REQUEST de haute précision à l'autre agent
  - corrections manuelles de l'utilisateur -> apprentissage de ses préférences

Lancement :  python -m agents.agent_services --port 5002 --pair http://127.0.0.1:5001
"""
import argparse
import json
import time
from collections import deque
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory

from agents.communication import Canal, creer_message, resumer
from agents.connaissance import BaseConnaissances
from agents.mapek import BoucleMAPEK

NOM = "agentServices"
DOSSIER_WEB = Path(__file__).resolve().parent.parent / "web"
FICHIER_PROFIL = Path(__file__).resolve().parent.parent / "profil_utilisateur.json"


class AgentServices(BoucleMAPEK):
    def __init__(self, url_pair, connaissances, fichier_profil=FICHIER_PROFIL):
        super().__init__(NOM, connaissances, periode=0.5)
        self.canal = Canal(url_pair)
        self.fichier_profil = Path(fichier_profil)

        self.contexte = None            # dernier contexte reçu
        self.derniere_reception = None
        self.historique_recu = 0        # contextes reçus en différé (store-and-forward)
        self.en_panne = False           # simulation d'une panne (widget)

        self.mode_service = "Autonome"  # Connecte | Autonome (aucun contexte reçu au départ)
        self.services = {"climatisation": "Arrêt", "consigne": None, "lampe": 0,
                         "notifications": "Normal", "situation": None}
        self.preferences = self._charger_profil()
        self.correction_en_cours = {}   # consigne fixée à la main pour la situation actuelle

        self.notifications_en_attente = []
        self.notifications_livrees = deque(maxlen=20)

        self.haute_precision = "inactive"  # inactive | demandee | active | refusee
        self.date_refus = 0.0
        self.date_accord = 0.0
        self.date_loin_seuil = time.time()
        self.dernier_etat_envoye = None
        self.date_etat_envoye = 0.0
        self.messages_recus = deque(maxlen=40)
        self.symptomes = []

    # ------------------------------------------------------------ profil appris
    def _charger_profil(self):
        if self.fichier_profil.exists():
            return json.loads(self.fichier_profil.read_text(encoding="utf-8"))
        return {}

    def _sauver_profil(self):
        self.fichier_profil.write_text(json.dumps(self.preferences, indent=2,
                                                  ensure_ascii=False), encoding="utf-8")

    def consigne_pour(self, situation):
        """Consigne = correction en cours > préférence apprise > valeur de l'ontologie."""
        if situation in self.correction_en_cours:
            return self.correction_en_cours[situation]
        if situation in self.preferences:
            return self.preferences[situation]
        return self.k.situations[situation]["consigne"]

    # =================================================================== MONITOR
    def surveiller(self):
        silence = (time.time() - self.derniere_reception) if self.derniere_reception else None
        return {"silence": silence, "contexte": self.contexte}

    # =================================================================== ANALYZE
    def analyser(self, d):
        p = self.k.parametres
        symptomes = []
        if d["contexte"] is None or d["silence"] > p["delaiSilenceMax"]:
            symptomes.append("contexte_perime")
        if d["contexte"] is not None:
            situation = d["contexte"]["situation"]
            consigne = self.consigne_pour(situation)
            if consigne is not None and "contexte_perime" not in symptomes:
                t, tol = d["contexte"]["mesures"]["temperature"], p["toleranceTemperature"]
                distance = min(abs(t - (consigne + tol)), abs(t - (consigne - tol)))
                if distance < p["margeHautePrecision"]:
                    symptomes.append("proche_seuil")
        if self.notifications_en_attente:
            symptomes.append("notifications_en_attente")
        self.symptomes = symptomes
        return symptomes

    # ====================================================================== PLAN
    def planifier(self, symptomes):
        p = self.k.parametres
        plan = {"actions_acl": []}

        # 1) Mode de fonctionnement de l'agent
        plan["mode_service"] = "Autonome" if "contexte_perime" in symptomes else "Connecte"
        if self.contexte is None:
            plan["services"] = dict(self.services)
            return plan

        # 2) Services adaptés à la situation (context-awareness)
        ctx = self.contexte
        situation = ctx["situation"]
        if situation != self.services["situation"]:
            self.correction_en_cours.clear()  # une correction ne vaut que pour la situation
        infos = self.k.situations[situation]
        t, lum = ctx["mesures"]["temperature"], ctx["mesures"]["luminosite"]
        consigne = self.consigne_pour(situation)
        clim_actuelle = self.services["climatisation"]

        if plan["mode_service"] == "Autonome":
            clim = "Arrêt (sécurité)"  # pas d'action physique sur des données périmées
        elif consigne is None:  # salle vide : on ne protège que les extrêmes
            if t < p["consigneMinEco"]:
                clim = "Chauffage"
            elif t > p["consigneMaxEco"]:
                clim = "Refroidissement"
            else:
                clim = "Veille éco"
        else:
            tol = p["toleranceTemperature"]
            if t > consigne + tol or (clim_actuelle == "Refroidissement" and t > consigne):
                clim = "Refroidissement"   # hystérésis : on continue jusqu'à la consigne
            elif t < consigne - tol or (clim_actuelle == "Chauffage" and t < consigne):
                clim = "Chauffage"
            else:
                clim = "Arrêt"

        cible = infos["eclairage"]
        lampe = 0 if cible <= 0 else int(round(max(0.0, min(1.0, (cible - lum) / cible)) * 100))
        plan["services"] = {"climatisation": clim, "consigne": consigne, "lampe": lampe,
                            "notifications": infos["notifications"], "situation": situation}

        # 3) Coopération avec l'Agent Contexte : demander plus de précision si besoin
        maintenant = time.time()
        if (self.haute_precision == "active" and not ctx.get("haute_precision_acceptee", True)
                and ctx["horodatage"] > self.date_accord + 0.5):
            # L'Agent Contexte a abandonné la haute précision (ex. batterie devenue faible)
            self.haute_precision = "inactive"
            self.tracer("A", "l'Agent Contexte a abandonné la haute précision")
        if "proche_seuil" in symptomes and situation != "Absent":
            self.date_loin_seuil = maintenant
            if self.haute_precision == "inactive" or (
                    self.haute_precision == "refusee" and maintenant - self.date_refus > 15):
                plan["actions_acl"].append("REQUEST")
        elif self.haute_precision == "active" and maintenant - self.date_loin_seuil > 3:
            plan["actions_acl"].append("CANCEL")
        return plan

    # =================================================================== EXECUTE
    def executer(self, plan):
        with self.verrou:
            if plan["mode_service"] != self.mode_service:
                self.tracer("E", f"mode {self.mode_service} → {plan['mode_service']}")
                self.mode_service = plan["mode_service"]
            anciens = self.services
            self.services = plan["services"]
            for cle in ("situation", "climatisation", "notifications"):
                if anciens.get(cle) != self.services.get(cle) and self.services.get(cle):
                    self.tracer("E", f"{cle} : {anciens.get(cle)} → {self.services[cle]}")
            self._livrer_notifications()
            etat = {"type": "etat_actionneurs",
                    "climatisation": self.services["climatisation"],
                    "lampe": self.services["lampe"]}
            a_envoyer = etat != self.dernier_etat_envoye or time.time() - self.date_etat_envoye > 5

        if a_envoyer and self.contexte is not None and not self.en_panne:
            ok, _, _ = self.canal.envoyer(creer_message("INFORM", NOM, "agentContexte", etat))
            if ok:
                self.dernier_etat_envoye, self.date_etat_envoye = etat, time.time()

        for action in plan["actions_acl"]:
            self._demander_haute_precision(action)

    def _demander_haute_precision(self, performative):
        if self.en_panne:
            return
        msg = creer_message(performative, NOM, "agentContexte", {"action": "haute_precision"})
        if performative == "REQUEST":
            self.haute_precision = "demandee"
            self.tracer("P", "température proche d'un seuil : demande de haute précision")
        ok, reponse, _ = self.canal.envoyer(msg)
        if not ok:
            self.haute_precision = "inactive"
            return
        self.messages_recus.appendleft({"heure": time.strftime("%H:%M:%S"), "sens": "←",
                                        "performative": reponse.get("performative", "?"),
                                        "resume": resumer(reponse.get("content", {})),
                                        "statut": "réponse"})
        if performative == "CANCEL":
            self.haute_precision = "inactive"
            self.tracer("E", "haute précision plus nécessaire : annulation envoyée")
        elif reponse.get("performative") == "AGREE":
            self.haute_precision, self.date_accord = "active", time.time()
        else:
            self.haute_precision, self.date_refus = "refusee", time.time()
            self.tracer("A", f"refus de l'Agent Contexte : {reponse['content'].get('raison')}")

    # --------------------------------------------- service S3 : notifications
    def _livrer_notifications(self):
        if self.services["notifications"] == "Normal" and self.notifications_en_attente:
            n = len(self.notifications_en_attente)
            for notif in self.notifications_en_attente:
                notif["livraison"] = f"résumé différé ({time.strftime('%H:%M:%S')})"
                self.notifications_livrees.appendleft(notif)
            self.notifications_en_attente.clear()
            self.tracer("E", f"utilisateur disponible : {n} notification(s) livrée(s) en résumé")

    def nouvelle_notification(self, texte, urgente):
        with self.verrou:
            notif = {"texte": texte, "urgente": urgente, "recue": time.strftime("%H:%M:%S")}
            if urgente or self.services["notifications"] == "Normal":
                notif["livraison"] = "immédiate"
                self.notifications_livrees.appendleft(notif)
            else:
                self.notifications_en_attente.append(notif)
                self.tracer("E", f"notification différée (mode {self.services['notifications']})")

    # ---------------------------------- apprentissage des préférences (K mis à jour)
    def correction_utilisateur(self, delta):
        with self.verrou:
            situation = self.services.get("situation")
            if situation is None or self.consigne_pour(situation) is None:
                return False
            nouvelle = round(self.consigne_pour(situation) + delta, 1)
            self.correction_en_cours[situation] = nouvelle
            ancienne = self.preferences.get(situation, self.k.situations[situation]["consigne"])
            alpha = self.k.parametres["tauxApprentissage"]
            self.preferences[situation] = round((1 - alpha) * ancienne + alpha * nouvelle, 2)
            self._sauver_profil()
            self.tracer("K", f"préférence apprise pour {situation} : "
                             f"{ancienne:.2f} → {self.preferences[situation]:.2f} °C")
            return True

    # ---------------------------------------------------------- réception ACL
    def recevoir(self, msg):
        contenu = msg["content"]
        self.messages_recus.appendleft({"heure": time.strftime("%H:%M:%S"), "sens": "←",
                                        "performative": msg["performative"],
                                        "resume": resumer(contenu), "statut": "reçu"})
        if msg["performative"] != "INFORM":
            return
        with self.verrou:
            if contenu.get("type") == "contexte":
                nouveau = contenu
            elif contenu.get("type") == "lot_contexte":
                if contenu.get("historique"):  # anciens contextes : on les comptabilise
                    self.historique_recu += len(contenu["elements"])
                    self.tracer("M", f"{len(contenu['elements'])} contextes reçus en différé")
                    return
                nouveau = contenu["elements"][-1]
            else:
                return
            if self.contexte is None or nouveau["horodatage"] >= self.contexte["horodatage"]:
                self.contexte = nouveau
            self.derniere_reception = time.time()

    def etat(self):
        with self.verrou:
            journal_acl = sorted(list(self.canal.journal) + list(self.messages_recus),
                                 key=lambda e: e["heure"], reverse=True)[:30]
            silence = (time.time() - self.derniere_reception) if self.derniere_reception else None
            return {
                "agent": NOM,
                "en_panne": self.en_panne,
                "mode_service": self.mode_service,
                "silence": None if silence is None else round(silence, 1),
                "contexte": self.contexte,
                "services": self.services,
                "symptomes": self.symptomes,
                "haute_precision": self.haute_precision,
                "preferences": self.preferences,
                "consignes_ontologie": {s: v["consigne"] for s, v in self.k.situations.items()},
                "notifications_en_attente": self.notifications_en_attente,
                "notifications_livrees": list(self.notifications_livrees),
                "historique_recu": self.historique_recu,
                "journal_mapek": list(self.journal_mapek),
                "journal_acl": journal_acl,
            }


def creer_application(agent):
    app = Flask(__name__)

    @app.get("/")
    def widget():
        return send_from_directory(DOSSIER_WEB, "widget_services.html")

    @app.get("/style.css")
    def style():
        return send_from_directory(DOSSIER_WEB, "style.css")

    @app.get("/tableau")
    def tableau():
        return send_from_directory(DOSSIER_WEB, "tableau.html")

    @app.get("/api/etat")
    def api_etat():
        return jsonify(agent.etat())

    @app.post("/api/notification")
    def api_notification():
        d = request.get_json(force=True)
        agent.nouvelle_notification(d.get("texte", "Nouveau message"), bool(d.get("urgente")))
        return jsonify({"ok": True})

    @app.post("/api/consigne")
    def api_consigne():
        return jsonify({"ok": agent.correction_utilisateur(float(request.get_json(force=True)["delta"]))})

    @app.post("/api/panne")
    def api_panne():
        agent.en_panne = bool(request.get_json(force=True)["en_panne"])
        agent.tracer("!", "panne simulée" if agent.en_panne else "fin de la panne simulée")
        return jsonify({"ok": True})

    @app.post("/api/oublier_preferences")
    def api_oublier():
        with agent.verrou:
            agent.preferences.clear()
            agent._sauver_profil()
        return jsonify({"ok": True})

    @app.post("/acl")
    def acl():
        if agent.en_panne:
            return jsonify({"erreur": "agent indisponible (panne simulée)"}), 503
        agent.recevoir(request.get_json(force=True))
        return jsonify({"statut": "reçu"})

    return app


def main():
    parser = argparse.ArgumentParser(description="Agent Services (widget n°2)")
    parser.add_argument("--port", type=int, default=5002)
    parser.add_argument("--pair", default="http://127.0.0.1:5001",
                        help="adresse de l'Agent Contexte")
    parser.add_argument("--ontologie", default=None, help="fichier .owl à utiliser")
    parser.add_argument("--profil", default=str(FICHIER_PROFIL), help="fichier des préférences apprises")
    args = parser.parse_args()
    k = BaseConnaissances(args.ontologie) if args.ontologie else BaseConnaissances()
    agent = AgentServices(args.pair, k, args.profil)
    agent.demarrer()
    print(f"Agent Services : http://localhost:{args.port}")
    creer_application(agent).run(host="0.0.0.0", port=args.port, threaded=True)


if __name__ == "__main__":
    main()