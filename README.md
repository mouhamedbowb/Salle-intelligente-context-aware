# Salle intelligente context-aware : système auto-adaptatif à deux agents-widgets

Mini-projet du module **Architecture des systèmes pervasifs** (Master 2).

Une mini-application **context-aware** qui offre des services à l'utilisateur **de manière non intrusive** :
l'utilisateur n'a rien à demander, l'environnement s'adapte à sa situation.
Le système repose sur **deux widgets web, chacun piloté par un agent autonome**. Les deux agents
communiquent par messages de type FIPA-ACL, et chacun **s'auto-adapte** grâce à une **boucle MAPE-K**
dont la base de connaissances est une **ontologie OWL éditable dans Protégé**.

![Tableau de bord](capture_tableau.png)

---

## 1. Lancer le projet

Prérequis : Python 3.10 ou plus récent.

```bash
pip install -r requirements.txt
python lancer.py
```

Le navigateur s'ouvre sur `http://localhost:5001/tableau`, qui affiche les deux widgets côte à côte.
Chaque widget est aussi accessible seul : `http://localhost:5001` (Agent Contexte) et `http://localhost:5002` (Agent Services).

On peut aussi lancer chaque agent dans son propre terminal, éventuellement sur deux machines différentes :

```bash
python -m agents.agent_contexte --port 5001 --pair http://<ip-machine-2>:5002
python -m agents.agent_services --port 5002 --pair http://<ip-machine-1>:5001
```

Tests automatiques (25 vérifications, environ 3 minutes) :

```bash
python tests/test_scenarios.py
```

---

## 2. Objectif et services offerts

**Objectif** : une salle de travail (bureau, salle d'étude) qui adapte le confort et l'information à la
situation de l'utilisateur, sans qu'il ait besoin de toucher à quoi que ce soit.

| Service | Ce qu'il fait | Pourquoi c'est non intrusif |
|---|---|---|
| S1 Confort thermique | Chauffage ou climatisation selon la consigne de la situation | La consigne est choisie automatiquement et apprise à partir des corrections de l'utilisateur |
| S2 Éclairage adaptatif | La lampe complète la lumière naturelle jusqu'au niveau voulu pour la situation | Aucun réglage manuel |
| S3 Notifications discrètes | Messages normaux différés pendant la concentration, une réunion ou le repos, puis livrés en résumé | L'utilisateur n'est pas interrompu ; les messages urgents passent toujours |
| S4 Économie d'énergie | Mise en veille quand la salle est vide (on ne protège que les températures extrêmes) | Automatique |

---

## 3. Contexte traité

| Catégorie | Information | Capteur (simulé dans le widget 1) |
|---|---|---|
| Utilisateur | présence | détecteur de présence (PIR) |
| Utilisateur | agenda (aucun, travail, réunion) | calendrier |
| Utilisateur | heure | horloge |
| Physique | température intérieure et extérieure | thermomètres |
| Physique | lumière naturelle (lux) | capteur de luminosité |
| Physique | niveau sonore (dB) | microphone |
| Système | batterie de l'agent capteur | jauge de batterie |
| Système | pertes et latence du réseau, disponibilité de l'autre agent | sonde réseau (mesurée sur les vrais envois) |

La température intérieure évolue d'elle-même : elle tend vers la température extérieure et réagit à la
climatisation commandée par le widget 2. La boucle est donc fermée.

---

## 4. Prise en compte du contexte

1. **Acquisition** : l'Agent Contexte lit ses capteurs toutes les 0,25 s.
2. **Interprétation** : le contexte bas niveau est transformé en **situation** par les règles de
   l'ontologie (individus `RegleSituation`, évalués par priorité décroissante) :

| Règle | Priorité | Condition | Situation |
|---|---|---|---|
| RS_Absence | 100 | personne présente = non | Absent |
| RS_Reunion | 90 | agenda = réunion | Reunion |
| RS_Concentration | 80 | agenda = travail et bruit < 50 dB | Concentration |
| RS_Repos | 70 | heure ≥ 22 h ou < 7 h | Repos |
| RS_ParDefaut | 0 | présent | Disponible |

3. **Diffusion** : la situation et les mesures sont envoyées à l'Agent Services (message `INFORM`).
   Un changement de situation est envoyé **immédiatement**, quel que soit le mode de communication.
4. **Exploitation** : l'Agent Services choisit les services correspondant à la situation
   (consigne, niveau d'éclairage, mode de notification, tous lus dans l'ontologie).

---

## 5. Mécanismes d'adaptation (implémentés)

Chaque agent exécute sa propre boucle **MAPE-K** (`agents/mapek.py`). Les étapes sont visibles en direct
dans le journal de chaque widget (M, A, P, E, K).

### Agent Contexte : adaptation de la communication

| Politique (ontologie) | Condition | Mode choisi | Effet |
|---|---|---|---|
| P_PairInjoignable | 3 échecs consécutifs | ModeDeconnecte | stockage local, sonde toutes les 3 s, renvoi de l'historique à la reconnexion (*store-and-forward*) |
| P_BatterieFaible | batterie < 20 % | ModeEconomie | envoi toutes les 5 s et seulement si la température a varié d'au moins 0,5 °C |
| P_PertesReseau | pertes mesurées > 30 % | ModeDegrade | messages regroupés par lots de 3, jusqu'à 4 tentatives |
| P_LatenceElevee | latence mesurée > 800 ms | ModeDegrade | idem |
| (demande du widget 2) | REQUEST accepté | ModeHautePrecision | envoi toutes les 0,5 s |
| aucune | | ModeNormal | envoi chaque seconde |

### Agent Services : adaptation des services

- **Context-awareness** : services choisis selon la situation reçue.
- **Mode autonome** : sans nouvelles depuis plus de 8 s, l'agent ne pilote plus la climatisation sur des
  données périmées (« Arrêt (sécurité) ») et revient en mode connecté dès qu'un contexte arrive.
- **Coopération et négociation** : quand la température est à moins de 0,2 °C d'un seuil de décision,
  l'Agent Services envoie un `REQUEST` de haute précision. L'Agent Contexte répond `AGREE` si sa batterie
  est au-dessus de 30 %, sinon `REFUSE` avec la raison. Un `CANCEL` est envoyé quand ce n'est plus utile.
- **Apprentissage des préférences** : quand l'utilisateur corrige la consigne (boutons ± 0,5 °C),
  la correction s'applique tout de suite pour la situation en cours, et la préférence de cette situation
  est mise à jour par lissage exponentiel : `préférence = 0,7 × ancienne + 0,3 × correction`
  (fichier `profil_utilisateur.json`). La prochaine fois que la situation revient, la consigne apprise est utilisée.

### Connaissance modifiable à chaud

Les agents relisent l'ontologie dès que le fichier `.owl` change. Si on modifie un seuil dans Protégé et
qu'on enregistre, le nouveau comportement s'applique sans redémarrer (le test n°7 le vérifie).

---

## 6. Architecture générale

```
            Widget 1 (port 5001)                          Widget 2 (port 5002)
   ┌──────────────────────────────────┐          ┌──────────────────────────────────┐
   │ Interface web (sliders capteurs) │          │ Interface web (services, notifs) │
   ├──────────────────────────────────┤  INFORM  ├──────────────────────────────────┤
   │ AGENT CONTEXTE                   │ ───────► │ AGENT SERVICES                   │
   │  Acquisition des capteurs        │          │  Choix des services S1 à S4      │
   │  Interprétation -> situation     │ ◄─────── │  Notifications différées         │
   │  Boucle MAPE-K (communication)   │ REQUEST/ │  Boucle MAPE-K (services)        │
   │  Canal + sonde réseau            │ CANCEL   │  Apprentissage des préférences   │
   └───────────────┬──────────────────┘ AGREE/   └───────────────┬──────────────────┘
                   │                    REFUSE                   │
                   └──────────────┐                ┌─────────────┘
                                  ▼                ▼
                    K : ontologie OWL salle_intelligente.owl
                    (situations, règles, modes, politiques, paramètres, règles SWRL)
                    éditable dans Protégé
```

Fichiers :

```
projet_context_aware/
├── lancer.py                       démarre les 2 agents et ouvre le tableau de bord
├── requirements.txt
├── ontologie/
│   ├── generer_ontologie.py        construit l'ontologie (source unique des seuils)
│   └── salle_intelligente.owl      ontologie OWL (RDF/XML) à ouvrir dans Protégé
├── agents/
│   ├── connaissance.py             lecture de l'ontologie + moteur de règles à priorités
│   ├── mapek.py                    squelette commun de la boucle MAPE-K
│   ├── communication.py            messages ACL, canal HTTP, simulation et mesure du réseau
│   ├── agent_contexte.py           widget 1
│   └── agent_services.py           widget 2
├── web/                            interfaces des widgets et tableau de bord
└── tests/test_scenarios.py         tests de bout en bout
```

### Technologies d'IA utilisées

- **Représentation des connaissances par ontologie OWL** (Web sémantique), éditée avec Protégé et lue par
  la bibliothèque Python owlready2.
- **Raisonnement à base de règles** : règles SWRL dans l'ontologie, et un moteur de règles à priorités en
  Python qui applique les mêmes règles (avec valeurs par défaut, ce que SWRL ne permet pas car il n'a pas
  de négation).
- **Système multi-agents** : deux agents autonomes qui communiquent et négocient avec des performatives
  inspirées de FIPA-ACL (INFORM, REQUEST, AGREE, REFUSE, CANCEL).
- **Informatique autonomique** : boucle MAPE-K (modèle d'IBM) pour l'auto-adaptation.
- **Apprentissage incrémental simple** des préférences de l'utilisateur (lissage exponentiel). Il s'agit
  d'un apprentissage volontairement léger, pas d'un modèle de deep learning.

---

## 7. Utiliser l'ontologie dans Protégé

1. Ouvrir `ontologie/salle_intelligente.owl` (File > Open).
2. Onglet **Entities** : classes (`Agent`, `Contexte`, `Situation`, `ModeCommunication`,
   `PolitiqueAdaptation`, `RegleSituation`...) et individus (`agentContexte`, `Concentration`, `P_BatterieFaible`...).
3. Les **règles SWRL** sont dans la vue **Rules** (si elle n'est pas affichée, elle se trouve dans le menu
   Window ; l'emplacement exact peut varier selon la version de Protégé).
4. Pour tester les règles, l'individu `etatExemple` (présent, agenda travail, 40 dB, batterie 15 %) doit
   être classé en `Concentration` et `ModeEconomie` après raisonnement. Les règles utilisent des
   *built-ins* SWRL (`lessThan`, `greaterThan`...). À vérifier sur votre version de Protégé : le
   raisonneur HermiT fourni par défaut ne gère pas ces *built-ins*, il faut un raisonneur qui les gère
   (par exemple Pellet, installable comme extension).
5. Pour modifier un seuil : choisir l'individu (ex. `P_BatterieFaible`), changer la valeur de `seuil`,
   enregistrer. Les agents en cours d'exécution prennent la nouvelle valeur en compte.

Pour régénérer l'ontologie d'origine : `python ontologie/generer_ontologie.py`
(attention : cela écrase les modifications faites dans Protégé).

---

## 8. Scénario de démonstration conseillé

1. Agenda = **travail personnel** : situation **Concentration**, notifications **Silencieux**.
2. Widget 2 : « Simuler un message » (mis en attente), puis « Simuler un message urgent » (livré).
3. Agenda = **aucun événement** : **Disponible**, le message en attente est livré en résumé.
4. Batterie à 15 % : le widget 1 passe en **ModeEconomie**.
5. Perte réseau à 60 % : **ModeDegrade** après quelques secondes de mesure.
6. Widget 2 : « Simuler une panne » : le widget 1 passe en **ModeDeconnecte** et stocke les contextes ;
   le widget 2 passe en **Autonome**. Rétablir : l'historique est renvoyé.
7. Présence = **absent** : lampe éteinte, climatisation en **veille éco**.
8. Boutons ± 0,5 °C : la préférence apprise apparaît dans « Préférences apprises ».

Remarque : les capteurs sont simulés pour permettre la démonstration sans matériel. Les messages
transitent réellement en HTTP entre deux processus indépendants, et les pannes du pair sont réellement détectées.
