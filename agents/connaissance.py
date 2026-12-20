"""
Base de connaissances (K de MAPE-K) : lecture de l'ontologie OWL et moteur de règles.

L'ontologie est relue automatiquement si le fichier .owl change sur le disque :
on peut donc modifier un seuil dans Protégé, enregistrer, et les agents
appliquent la nouvelle valeur sans redémarrer.
"""
import operator
import threading
from pathlib import Path

from owlready2 import World

IRI_ONTOLOGIE = "http://example.org/salle_intelligente.owl#"
CHEMIN_ONTOLOGIE = Path(__file__).resolve().parent.parent / "ontologie" / "salle_intelligente.owl"

OPERATEURS = {"<": operator.lt, "<=": operator.le, ">": operator.gt,
              ">=": operator.ge, "==": operator.eq}


class BaseConnaissances:
    def __init__(self, chemin=CHEMIN_ONTOLOGIE):
        self.chemin = Path(chemin)
        self._verrou = threading.Lock()
        self._date_fichier = None
        self.situations, self.regles, self.modes = {}, [], {}
        self.politiques, self.parametres = [], {}
        self.recharger_si_modifiee()

    # ------------------------------------------------------------------ lecture
    def recharger_si_modifiee(self):
        """Relit l'ontologie si le fichier a changé. Renvoie True si rechargée."""
        date = self.chemin.stat().st_mtime
        if date == self._date_fichier:
            return False
        with self._verrou:
            monde = World()  # monde neuf : pas de cache d'une version précédente
            # On ouvre le fichier nous-mêmes : passer un chemin « file:///C:/... » à
            # owlready2 ne fonctionne pas sous Windows.
            with open(self.chemin, "rb") as fichier:
                onto = monde.get_ontology(IRI_ONTOLOGIE).load(fileobj=fichier)

            self.situations = {
                s.name: {
                    "consigne": s.consigneTemperature,  # None pour « Absent »
                    "eclairage": s.eclairageCible,
                    "notifications": s.modeNotification,
                    "description": s.description,
                }
                for s in onto.Situation.instances()
            }
            self.regles = sorted(
                (
                    {
                        "nom": r.name,
                        "priorite": r.priorite,
                        "presence": r.exigePresence,
                        "agenda": r.exigeAgenda,
                        "sonore_max": r.sonoreMax,
                        "heure_debut": r.heureDebut,
                        "heure_fin": r.heureFin,
                        "situation": r.conclutSituation.name,
                    }
                    for r in onto.RegleSituation.instances()
                ),
                key=lambda r: -r["priorite"],
            )
            self.modes = {
                m.name: {
                    "intervalle": m.intervalleEnvoi,
                    "taille_lot": m.tailleLot,
                    "seuil_variation": m.seuilVariation,
                    "tentatives": m.tentativesMax,
                    "description": m.description,
                }
                for m in onto.ModeCommunication.instances()
            }
            self.politiques = sorted(
                (
                    {
                        "nom": p.name,
                        "indicateur": p.surIndicateur,
                        "operateur": p.operateur,
                        "seuil": p.seuil,
                        "mode": p.declencheMode.name,
                        "priorite": p.priorite,
                    }
                    for p in onto.PolitiqueAdaptation.instances()
                ),
                key=lambda p: -p["priorite"],
            )
            param = onto.parametres
            self.parametres = {
                prop.name: prop[param][0]
                for prop in param.get_properties()
                if prop[param]
            }
            self._date_fichier = date
            monde.close()
        return True

    # ------------------------------------------------- interprétation du contexte
    def inferer_situation(self, contexte):
        """Contexte bas niveau -> situation (règle applicable de plus haute priorité)."""
        for r in self.regles:
            if r["presence"] is not None and contexte["presence"] != r["presence"]:
                continue
            if r["agenda"] is not None and contexte["agenda"] != r["agenda"]:
                continue
            if r["sonore_max"] is not None and not contexte["niveau_sonore"] < r["sonore_max"]:
                continue
            if r["heure_debut"] is not None:
                h, deb, fin = contexte["heure"], r["heure_debut"], r["heure_fin"]
                dans_plage = (deb <= h < fin) if deb < fin else (h >= deb or h < fin)
                if not dans_plage:
                    continue
            return r["situation"], r["nom"]
        return "Disponible", "aucune"

    # --------------------------------------------------- analyse de l'adaptation
    def politiques_declenchees(self, indicateurs):
        """Liste des politiques dont la condition est vraie, par priorité décroissante."""
        resultat = []
        for p in self.politiques:
            valeur = indicateurs.get(p["indicateur"])
            if valeur is not None and OPERATEURS[p["operateur"]](valeur, p["seuil"]):
                resultat.append(p)
        return resultat