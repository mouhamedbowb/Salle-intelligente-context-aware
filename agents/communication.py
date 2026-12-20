"""
Communication entre agents : messages inspirés de FIPA-ACL transportés en HTTP/JSON.

Performatives utilisées :
  INFORM  : transmettre une information (contexte, état des actionneurs)
  REQUEST : demander une action (ex. passer en haute précision)
  AGREE   : accepter une demande
  REFUSE  : refuser une demande (avec la raison)
  CANCEL  : annuler une demande précédente
"""
import itertools
import random
import time
import uuid
from collections import deque

import requests

_compteur = itertools.count(1)


def creer_message(performative, emetteur, destinataire, contenu, en_reponse_a=None):
    return {
        "performative": performative,
        "sender": emetteur,
        "receiver": destinataire,
        "content": contenu,
        "language": "json",
        "ontology": "salle_intelligente",
        "conversation_id": str(uuid.uuid4())[:8],
        "reply_with": f"m{next(_compteur)}",
        "in_reply_to": en_reponse_a,
        "timestamp": time.time(),
    }


class Canal:
    """Envoie des messages ACL à un autre agent.

    Le canal peut simuler un réseau pervasif de mauvaise qualité (pertes et latence)
    pour tester l'auto-adaptation sans matériel réel. Une panne réelle (agent arrêté)
    est aussi détectée : erreur de connexion ou réponse HTTP différente de 200.
    """

    def __init__(self, url_destinataire, perte_pct=0.0, latence_ms=0.0, delai_attente=2.0):
        self.url = url_destinataire.rstrip("/") + "/acl"
        self.perte_pct = perte_pct
        self.latence_ms = latence_ms
        self.delai_attente = delai_attente
        self.journal = deque(maxlen=40)
        # Sonde réseau : mesures réelles du lien sur une fenêtre glissante de 15 s
        self.fenetre = 15.0
        self.tentatives = deque(maxlen=30)    # (instant, réussie ?)
        self.latences = deque(maxlen=30)      # (instant, durée en ms) des tentatives réussies

    def _recents(self, file):
        limite = time.time() - self.fenetre
        return [v for t, v in list(file) if t >= limite]

    @property
    def perte_observee(self):
        recents = self._recents(self.tentatives)
        return 100.0 * recents.count(False) / len(recents) if recents else 0.0

    @property
    def latence_observee(self):
        recents = self._recents(self.latences)
        return sum(recents) / len(recents) if recents else 0.0

    def oublier_mesures(self):
        self.tentatives.clear()
        self.latences.clear()

    def envoyer(self, message, tentatives=1):
        """Renvoie (succès, réponse_ou_erreur, nb_tentatives_utilisées)."""
        derniere_erreur = "aucune tentative"
        for essai in range(1, tentatives + 1):
            debut = time.time()
            if self.latence_ms:
                time.sleep(self.latence_ms / 1000.0)
            if random.uniform(0, 100) < self.perte_pct:
                derniere_erreur = "message perdu (perte réseau simulée)"
                self.tentatives.append((time.time(), False))
                continue
            try:
                rep = requests.post(self.url, json=message, timeout=self.delai_attente)
                if rep.status_code == 200:
                    self.tentatives.append((time.time(), True))
                    self.latences.append((time.time(), (time.time() - debut) * 1000.0))
                    self._noter(message, "envoyé", essai)
                    return True, rep.json(), essai
                derniere_erreur = f"HTTP {rep.status_code}"  # pair en panne
            except requests.Timeout:
                derniere_erreur = "délai dépassé"
                self.tentatives.append((time.time(), False))   # compte comme une perte
            except requests.RequestException as exc:
                # Connexion refusée : c'est une indisponibilité du pair, pas une perte de
                # paquets. Elle est traitée par le compteur d'échecs consécutifs.
                derniere_erreur = f"injoignable ({type(exc).__name__})"
        self._noter(message, f"échec : {derniere_erreur}", tentatives)
        return False, derniere_erreur, tentatives

    def _noter(self, message, statut, essais):
        self.journal.appendleft({
            "heure": time.strftime("%H:%M:%S"),
            "sens": "→",
            "performative": message["performative"],
            "resume": resumer(message["content"]),
            "statut": statut + (f" ({essais} essais)" if essais > 1 else ""),
        })


def resumer(contenu):
    """Petit texte lisible pour le journal des widgets."""
    t = contenu.get("type") or contenu.get("action", "")
    if t == "contexte":
        return f"contexte : {contenu['situation']}, {contenu['mesures']['temperature']:.1f} °C"
    if t == "lot_contexte":
        return f"lot de {len(contenu['elements'])} contextes"
    if t == "etat_actionneurs":
        return f"actionneurs : clim {contenu['climatisation']}, lampe {contenu['lampe']} %"
    if "raison" in contenu:
        return f"{t} ({contenu['raison']})"
    return t
