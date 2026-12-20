"""
Squelette commun de la boucle autonomique MAPE-K (Monitor, Analyze, Plan, Execute,
sur une base de Knowledge partagée), modèle proposé par IBM pour l'autonomic computing.

Chaque agent hérite de cette classe et définit les 4 étapes.
"""
import threading
import time
from collections import deque


class BoucleMAPEK:
    def __init__(self, nom, connaissances, periode=0.5):
        self.nom = nom
        self.k = connaissances
        self.periode = periode
        self.verrou = threading.RLock()
        self.journal_mapek = deque(maxlen=40)
        self._arret = threading.Event()
        self._fil = None

    # Les 4 étapes, à définir dans chaque agent ---------------------------------
    def surveiller(self):          # Monitor : collecter les données
        raise NotImplementedError

    def analyser(self, donnees):   # Analyze : détecter les symptômes
        raise NotImplementedError

    def planifier(self, symptomes):  # Plan : choisir la configuration cible
        raise NotImplementedError

    def executer(self, plan):      # Execute : appliquer le plan
        raise NotImplementedError

    # ---------------------------------------------------------------------------
    def tracer(self, etape, texte):
        self.journal_mapek.appendleft(
            {"heure": time.strftime("%H:%M:%S"), "etape": etape, "texte": texte})

    def iteration(self):
        if self.k.recharger_si_modifiee():
            self.tracer("K", "ontologie rechargée (fichier modifié)")
        with self.verrou:
            donnees = self.surveiller()
            symptomes = self.analyser(donnees)
            plan = self.planifier(symptomes)
        self.executer(plan)  # hors verrou : peut envoyer des messages réseau

    def _boucle(self):
        while not self._arret.is_set():
            debut = time.time()
            try:
                self.iteration()
            except Exception as exc:  # la boucle ne doit jamais s'arrêter
                self.tracer("!", f"erreur : {exc!r}")
            self._arret.wait(max(0.0, self.periode - (time.time() - debut)))

    def demarrer(self):
        self._fil = threading.Thread(target=self._boucle, daemon=True, name=self.nom)
        self._fil.start()

    def arreter(self):
        self._arret.set()
