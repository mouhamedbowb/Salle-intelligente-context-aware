"""
Génère l'ontologie OWL « salle_intelligente.owl » (format RDF/XML, ouvrable dans Protégé).

L'ontologie est la base de connaissances (le « K » de la boucle MAPE-K) partagée
par les deux agents. Elle contient :
  - les concepts du contexte (physique, utilisateur, système) ;
  - les situations de l'utilisateur et les services associés ;
  - les règles d'interprétation du contexte (individus RegleSituation) ;
  - les modes de communication et les politiques d'adaptation ;
  - les mêmes règles écrites en SWRL, pour les vérifier dans Protégé.

Toutes les valeurs (seuils, consignes...) sont définies UNE seule fois ci-dessous,
puis écrites à la fois dans les individus lus par les agents et dans les règles SWRL.

Utilisation :  python ontologie/generer_ontologie.py
"""
from pathlib import Path

from owlready2 import (DataProperty, FunctionalProperty, Imp, ObjectProperty,
                       Thing, get_ontology)

IRI = "http://example.org/salle_intelligente.owl#"
FICHIER = Path(__file__).with_name("salle_intelligente.owl")

# ---------------------------------------------------------------------------
# 1. Valeurs de référence (source unique)
# ---------------------------------------------------------------------------
# Situations de l'utilisateur et services rendus dans chacune
SITUATIONS = {
    #  nom            consigne °C  éclairage lux  notifications   description
    "Absent":        (None, 0,   "Differe",    "Personne dans la salle : mode économie d'énergie"),
    "Concentration": (22.0, 500, "Silencieux", "Travail personnel au calme : ne pas déranger"),
    "Reunion":       (22.0, 400, "Silencieux", "Réunion prévue à l'agenda : ne pas déranger"),
    "Repos":         (24.0, 100, "Differe",    "Soirée ou nuit : ambiance tamisée"),
    "Disponible":    (23.0, 300, "Normal",     "Utilisateur présent et disponible"),
}

# Règles d'interprétation du contexte bas niveau en situation (priorité la plus haute gagne)
#  nom                       priorité  présence agenda      sonoreMax heureDebut heureFin  conclusion
REGLES_SITUATION = [
    ("RS_Absence",           100,     False,   None,        None,     None,      None,     "Absent"),
    ("RS_Reunion",            90,     True,    "reunion",   None,     None,      None,     "Reunion"),
    ("RS_Concentration",      80,     True,    "travail",   50.0,     None,      None,     "Concentration"),
    ("RS_Repos",              70,     True,    None,        None,     22,        7,        "Repos"),
    ("RS_ParDefaut",           0,     True,    None,        None,     None,      None,     "Disponible"),
]

# Modes de communication de l'Agent Contexte
#  nom                    intervalle s  taille lot  seuil variation °C  tentatives  description
MODES = {
    "ModeNormal":          (1.0, 1, 0.0, 3, "Envoi chaque seconde"),
    "ModeHautePrecision":  (0.5, 1, 0.0, 3, "Envoi rapide demandé par l'Agent Services"),
    "ModeEconomie":        (5.0, 1, 0.5, 2, "Batterie faible : envoi rare, seulement si changement"),
    "ModeDegrade":         (2.0, 3, 0.0, 4, "Réseau dégradé : messages regroupés par lots"),
    "ModeDeconnecte":      (3.0, 1, 0.0, 1, "Pair injoignable : stockage local puis renvoi"),
}

# Politiques d'adaptation (Analyse/Planification de l'Agent Contexte)
#  nom                      indicateur            opérateur seuil   mode cible        priorité
POLITIQUES = [
    ("P_PairInjoignable",   "echecs_consecutifs",  ">=",     3.0,   "ModeDeconnecte",  100),
    ("P_BatterieFaible",    "batterie",            "<",      20.0,  "ModeEconomie",     80),
    ("P_PertesReseau",      "perte_reseau",        ">",      30.0,  "ModeDegrade",      60),
    ("P_LatenceElevee",     "latence",             ">",      800.0, "ModeDegrade",      60),
]

# Paramètres globaux
PARAMETRES = {
    "toleranceTemperature": 0.5,         # °C autour de la consigne avant d'agir
    "consigneMinEco": 18.0,              # hors présence, on agit seulement hors [18, 27]
    "consigneMaxEco": 27.0,
    "delaiSilenceMax": 8.0,              # s sans nouvelles avant le mode autonome
    "margeHautePrecision": 0.2,          # °C : proximité d'un seuil qui déclenche la demande
    "batterieMinHautePrecision": 30.0,   # % minimum pour accepter la haute précision
    "tauxApprentissage": 0.3,            # poids d'une correction de l'utilisateur
}


def generer():
    onto = get_ontology(IRI)
    with onto:
        # -------------------------------------------------------------------
        # 2. Classes
        # -------------------------------------------------------------------
        class Agent(Thing): pass
        class AgentContexte(Agent): pass
        class AgentServices(Agent): pass

        class Widget(Thing): pass

        class Contexte(Thing): pass
        class ContextePhysique(Contexte): pass
        class ContexteUtilisateur(Contexte): pass
        class ContexteSysteme(Contexte): pass
        class EtatContexte(Contexte): pass          # photographie du contexte à un instant

        class Capteur(Thing): pass
        class Situation(Thing): pass
        class Service(Thing): pass
        class ModeCommunication(Thing): pass
        class PolitiqueAdaptation(Thing): pass
        class RegleSituation(Thing): pass
        class Parametres(Thing): pass

        # -------------------------------------------------------------------
        # 3. Propriétés objet
        # -------------------------------------------------------------------
        class estAfficheDans(ObjectProperty, FunctionalProperty):
            domain = [Agent]; range = [Widget]
        class communiqueAvec(ObjectProperty):
            domain = [Agent]; range = [Agent]
        class percoit(ObjectProperty):
            domain = [AgentContexte]; range = [Contexte]
        class utiliseCapteur(ObjectProperty):
            domain = [AgentContexte]; range = [Capteur]
        class mesure(ObjectProperty):
            domain = [Capteur]; range = [Contexte]
        class offre(ObjectProperty):
            domain = [AgentServices]; range = [Service]
        class aSituation(ObjectProperty):
            domain = [EtatContexte]; range = [Situation]
        class aModeCommunication(ObjectProperty):
            domain = [EtatContexte]; range = [ModeCommunication]
        class conclutSituation(ObjectProperty, FunctionalProperty):
            domain = [RegleSituation]; range = [Situation]
        class declencheMode(ObjectProperty, FunctionalProperty):
            domain = [PolitiqueAdaptation]; range = [ModeCommunication]

        # -------------------------------------------------------------------
        # 4. Propriétés de données
        # -------------------------------------------------------------------
        def prop_donnee(nom, domaine, type_python):
            return type(nom, (DataProperty, FunctionalProperty),
                        {"domain": [domaine], "range": [type_python]})

        # État du contexte (utilisé par les règles SWRL)
        presence = prop_donnee("presence", EtatContexte, bool)
        agenda = prop_donnee("agenda", EtatContexte, str)
        niveauSonore = prop_donnee("niveauSonore", EtatContexte, float)
        heure = prop_donnee("heure", EtatContexte, int)
        temperature = prop_donnee("temperature", EtatContexte, float)
        luminosite = prop_donnee("luminosite", EtatContexte, float)
        batterie = prop_donnee("batterie", EtatContexte, float)
        perteReseau = prop_donnee("perteReseau", EtatContexte, float)
        latence = prop_donnee("latence", EtatContexte, float)
        echecsConsecutifs = prop_donnee("echecsConsecutifs", EtatContexte, int)

        # Situations
        consigneTemperature = prop_donnee("consigneTemperature", Situation, float)
        eclairageCible = prop_donnee("eclairageCible", Situation, float)
        modeNotification = prop_donnee("modeNotification", Situation, str)
        description = prop_donnee("description", Thing, str)

        # Règles de situation
        priorite = prop_donnee("priorite", Thing, int)
        exigePresence = prop_donnee("exigePresence", RegleSituation, bool)
        exigeAgenda = prop_donnee("exigeAgenda", RegleSituation, str)
        sonoreMax = prop_donnee("sonoreMax", RegleSituation, float)
        heureDebut = prop_donnee("heureDebut", RegleSituation, int)
        heureFin = prop_donnee("heureFin", RegleSituation, int)

        # Modes de communication
        intervalleEnvoi = prop_donnee("intervalleEnvoi", ModeCommunication, float)
        tailleLot = prop_donnee("tailleLot", ModeCommunication, int)
        seuilVariation = prop_donnee("seuilVariation", ModeCommunication, float)
        tentativesMax = prop_donnee("tentativesMax", ModeCommunication, int)

        # Politiques d'adaptation
        surIndicateur = prop_donnee("surIndicateur", PolitiqueAdaptation, str)
        operateur = prop_donnee("operateur", PolitiqueAdaptation, str)
        seuil = prop_donnee("seuil", PolitiqueAdaptation, float)

        # Paramètres
        for nom_param in PARAMETRES:
            prop_donnee(nom_param, Parametres, float)

        # -------------------------------------------------------------------
        # 5. Individus
        # -------------------------------------------------------------------
        widget1 = Widget("WidgetContexte", description="Widget web n°1 (port 5001)")
        widget2 = Widget("WidgetServices", description="Widget web n°2 (port 5002)")
        agent_ctx = AgentContexte("agentContexte", estAfficheDans=widget1,
                                  description="Perçoit et interprète le contexte")
        agent_srv = AgentServices("agentServices", estAfficheDans=widget2,
                                  description="Rend les services à l'utilisateur")
        agent_ctx.communiqueAvec = [agent_srv]
        agent_srv.communiqueAvec = [agent_ctx]

        ctx_temp = ContextePhysique("ctxTemperature")
        ctx_lum = ContextePhysique("ctxLuminosite")
        ctx_bruit = ContextePhysique("ctxNiveauSonore")
        ctx_pres = ContexteUtilisateur("ctxPresence")
        ctx_agenda = ContexteUtilisateur("ctxAgenda")
        ctx_heure = ContexteUtilisateur("ctxHeure")
        ctx_bat = ContexteSysteme("ctxBatterie")
        ctx_res = ContexteSysteme("ctxReseau")
        agent_ctx.percoit = [ctx_temp, ctx_lum, ctx_bruit, ctx_pres, ctx_agenda,
                             ctx_heure, ctx_bat, ctx_res]
        capteurs = [
            ("capteurTemperature", ctx_temp), ("capteurLuminosite", ctx_lum),
            ("microphone", ctx_bruit), ("capteurPresencePIR", ctx_pres),
            ("calendrier", ctx_agenda), ("horloge", ctx_heure),
            ("jaugeBatterie", ctx_bat), ("sondeReseau", ctx_res),
        ]
        agent_ctx.utiliseCapteur = [Capteur(n, mesure=[c]) for n, c in capteurs]

        for nom_srv, desc in [
            ("ServiceConfortThermique", "Chauffage ou climatisation automatique"),
            ("ServiceEclairageAdaptatif", "Lampe réglée selon la lumière naturelle"),
            ("ServiceNotificationsDiscretes", "Notifications différées pendant la concentration"),
            ("ServiceEconomieEnergie", "Mise en veille en l'absence de l'utilisateur"),
        ]:
            agent_srv.offre.append(Service(nom_srv, description=desc))

        situations = {}
        for nom, (consigne, lux, notif, desc) in SITUATIONS.items():
            s = Situation(nom, eclairageCible=float(lux), modeNotification=notif,
                          description=desc)
            if consigne is not None:
                s.consigneTemperature = consigne
            situations[nom] = s

        for nom, prio, pres, ag, smax, hdeb, hfin, concl in REGLES_SITUATION:
            r = RegleSituation(nom, priorite=prio, exigePresence=pres,
                               conclutSituation=situations[concl])
            if ag is not None:
                r.exigeAgenda = ag
            if smax is not None:
                r.sonoreMax = smax
            if hdeb is not None:
                r.heureDebut, r.heureFin = hdeb, hfin

        modes = {}
        for nom, (inter, lot, var, tent, desc) in MODES.items():
            modes[nom] = ModeCommunication(nom, intervalleEnvoi=inter, tailleLot=lot,
                                           seuilVariation=var, tentativesMax=tent,
                                           description=desc)

        for nom, ind, op, s, mode, prio in POLITIQUES:
            PolitiqueAdaptation(nom, surIndicateur=ind, operateur=op, seuil=s,
                                declencheMode=modes[mode], priorite=prio)

        param = Parametres("parametres")
        for nom_param, valeur in PARAMETRES.items():
            setattr(param, nom_param, float(valeur))

        # Exemple d'état du contexte pour tester les règles SWRL dans Protégé
        EtatContexte("etatExemple", presence=True, agenda="travail", niveauSonore=40.0,
                     heure=10, temperature=26.0, luminosite=200.0, batterie=15.0,
                     perteReseau=5.0, latence=100.0, echecsConsecutifs=0)

        # -------------------------------------------------------------------
        # 6. Règles SWRL (même logique que les individus ci-dessus)
        # -------------------------------------------------------------------
        regles_swrl = []
        for nom, prio, pres, ag, smax, hdeb, hfin, concl in REGLES_SITUATION:
            if nom == "RS_ParDefaut":
                continue  # SWRL n'a pas de négation : la valeur par défaut est gérée par le moteur Python
            atomes = [f"EtatContexte(?c)", f"presence(?c, {str(pres).lower()})"]
            if ag is not None:
                atomes.append(f'agenda(?c, "{ag}")')
            if smax is not None:
                atomes += ["niveauSonore(?c, ?s)", f"lessThan(?s, {smax})"]
            if hdeb is not None:  # plage horaire qui passe minuit : deux règles
                regles_swrl.append(", ".join(atomes + ["heure(?c, ?h)", f"greaterThanOrEqual(?h, {hdeb})"])
                                   + f" -> aSituation(?c, {concl})")
                atomes += ["heure(?c, ?h)", f"lessThan(?h, {hfin})"]
            regles_swrl.append(", ".join(atomes) + f" -> aSituation(?c, {concl})")

        noms_swrl = {"echecs_consecutifs": "echecsConsecutifs", "batterie": "batterie",
                     "perte_reseau": "perteReseau", "latence": "latence"}
        builtins = {"<": "lessThan", ">": "greaterThan", ">=": "greaterThanOrEqual"}
        for nom, ind, op, s, mode, prio in POLITIQUES:
            valeur = int(s) if ind == "echecs_consecutifs" else s
            regles_swrl.append(f"EtatContexte(?c), {noms_swrl[ind]}(?c, ?v), {builtins[op]}(?v, {valeur})"
                               f" -> aModeCommunication(?c, {mode})")

        for texte in regles_swrl:
            Imp().set_as_rule(texte)

    onto.save(file=str(FICHIER), format="rdfxml")
    return FICHIER


if __name__ == "__main__":
    chemin = generer()
    print(f"Ontologie écrite dans {chemin}")
