# TrustScore — conception de référence (v3)

| Élément | Valeur |
|---|---|
| Statut | **Implémentée (E1 à E10, décembre 2026)** — `seasonal_calendar.py`, `profiles.py`, `seasonal_capacity.py`, `events.py`, `products.py`, `behaviour.py`, `views.py` ; backtest : REPORT §9 |
| Périmètre | Module scoring uniquement (`backend/app/modules/scoring/`, `backend/ml/scoring/`, `backend/tests/scoring/`, `frontend/features/scoring/`) |
| Public cible | Tout établissement financier ou wallet (établissement de paiement, institution de microfinance, banque) et ses clients |
| Documents liés | [METHODOLOGIE.md](METHODOLOGIE.md) (fondements) · [SCORING_CRITERIA.md](SCORING_CRITERIA.md) (grille actuelle) · [MODEL_CARD.md](MODEL_CARD.md) (gouvernance) |

Toutes les valeurs chiffrées des §5 à §9 sont des **paramètres configurables**. Leur provenance est
indiquée au §6.3 : officiel, sourcé, ou hypothèse. Les hypothèses sont à recalibrer sur les données
réelles de l'établissement partenaire.

---

## 1. Objet

TrustScore documente le profil financier de personnes peu ou pas bancarisées : micro-entrepreneurs,
salariés, étudiants, personnes sans emploi. Il aide le **prêteur partenaire** à décider **quoi**
financer, **combien**, et **à quel moment** du rythme de vie économique du client. Ce rythme
comprend la saison de son métier et les événements nationaux et religieux.

Une phrase résume le système :

> Le score mesure le risque et reste stable. La capacité suit la saison. Les événements déclenchent
> le bon produit au bon moment. L'humain décide.

## 2. Principes non négociables

| # | Principe | Conséquence |
|---|---|---|
| P1 | L'algorithme calcule, l'humain décide | Aucun octroi, refus ou montant automatique |
| P2 | Score stable (« through-the-cycle », Bâle) | Ni la saison ni un événement ne modifient le score de profil |
| P3 | La capacité suit la réalité du mois | Trésorerie nette mensuelle, DSCR ≥ 1,25 |
| P4 | Le besoin n'est pas la capacité | Un besoin lié à un événement se traite par un **produit adapté**, jamais par plus de score |
| P5 | La preuve va à la fiabilité | Opérations vérifiées et attestations : fiabilité oui, score non |
| P6 | Inconnu ≠ zéro | Donnée absente = exclue et signalée |
| P7 | Le profil fixe le calendrier, jamais les points | Même régularité = même score, quel que soit le profil |
| P8 | Prêt responsable | Épargne avant le crédit quand la capacité manque ; pas de promotion du crédit de consommation pendant les fêtes |
| P9 | Aucune donnée sensible | Genre, âge, région, religion pratiquée, réseau : exclus (audit uniquement) |
| P10 | Transparence à trois niveaux | Client : motifs sans chiffres. Agent : détail complet. Régulateur : méthode versionnée. |

## 3. Architecture

```
                 ┌────────────────────────── Données (contrats) ───────────────────────────┐
                 │ FinancialSummary (+ séries mensuelles)  TrustSummary  Profil  Remboursements │
                 └───────────────┬───────────────────────────────┬──────────────────────────┘
                                 │                               │
   C1 Profil client ─────────────┤                               │
   (type + métier, détection)    │                               │
                                 ▼                               ▼
   C2 Score de profil (stable) ── C3 Fiabilité ── C8 Score comportemental + échelle
                                 │
   C4 Calendrier socio-économique (base saisonnière par profil + couche hégire mobile)
                                 │
                                 ▼
   C5 Capacité saisonnière (trésorerie nette mensuelle, DSCR, échéancier, stress)
                                 │
   C6 Moteur d'événements ──► C7 Produits adaptés
                                 │
                                 ▼
   C9 Alertes + orientation R1–R3 ──► C10 Vues client / agent / régulateur
                                 │
   C11 Mises à jour (événements, mensuelle, versions)
```

## 4. C1 — Profil client

| Type de profil | Sous-catégorie | Revenus qui comptent pour la capacité | Parcours par défaut |
|---|---|---|---|
| `MICRO_ENTREPRENEUR` | Métier (§6.1) | Ventes, encaissements, revenus d'activité | Crédit saisonnier + échelle |
| `SALARIE` | Public / privé | Salaire (idéalement domicilié) | Crédit classique allégé aux mois chargés |
| `ETUDIANT` | Boursier / non boursier | Bourse, revenus réguliers de petits jobs | Avance sur bourse, très petits paliers |
| `SANS_EMPLOI` | Avec ou sans activité informelle | **Aucun** : les aides sociales ne servent pas de capacité | Épargne d'abord ; pas de crédit |

Règles :
- Le client **déclare** son profil, et ses **flux le confirment** : salaire régulier, versements
  de bourse, ventes.
- En cas d'incohérence, on lève l'alerte **W16_PROFILE_MISMATCH**.
- Si des ventes régulières apparaissent chez un `SANS_EMPLOI`, il **bascule** automatiquement en
  `MICRO_ENTREPRENEUR`.
- Les transferts familiaux comptent pour la **fiabilité**, jamais pour la capacité.

## 5. C2 et C3 — Score de profil et fiabilité

C'est la grille actuelle `grid-v2.0`, inchangée dans son principe (SCORING_CRITERIA §3) :
- **6 caractéristiques par tranches, sur 100 points :** marge 24, dettes 18, épargne 12,
  stabilité 20, régularité 20, historique 6.
- **Fenêtre glissante de 12 mois**, ce qui couvre un cycle saisonnier complet.

**Évolution v3 — stabilité corrigée de la saisonnalité**, quand les séries mensuelles existent :

```
attendu_m          = revenu_moyen × coef_revenus(profil, m)
écart_relatif_m    = (revenu_réel_m − attendu_m) / revenu_moyen
stabilité_saison   = max(0, 1 − écart-type(écart_relatif_m))
```

Une artisane forte en été et faible en hiver obtient donc une stabilité élevée. Sans série
mensuelle, la stabilité reste la valeur fournie par Sawti Pay.

**Implémenté (`series.py`).**
- **Activation automatique** dès qu'une série existe : `module_gateway.get_monthly_income_series`,
  ou un champ `monthly_income_series` du contrat.
- Seule la dernière suite de **mois consécutifs** est retenue, avec 6 mois minimum. Un mois
  manquant reste inconnu, jamais zéro.
- **Formule :** stabilité = brute + poids × (saisonnière − brute).
- **Poids = 1,0**, choisi sur le panel. C'est la meilleure option à la fois pour l'AUC (0,899
  contre 0,889) et pour l'écart de défaut entre profils saisonniers et plats (5,2 contre 6,0
  points). Voir REPORT §10.2.
- Le facteur explique « mesurée par rapport au rythme saisonnier de votre métier ».

La **fiabilité** reste inchangée : couverture 40 %, opérations vérifiées 20 %, historique 20 %,
attestations 20 %.

## 6. C4 — Calendrier socio-économique

### 6.1 Couche de base : calendriers saisonniers par profil

Chaque profil a un calendrier de **revenus** et un calendrier de **dépenses**, de janvier à
décembre. Chacun a une **moyenne de 1 (Σ = 12)**, comme les coefficients multiplicatifs de la
méthode X-11/X-13.

Les **événements à date fixe** (rentrée, été, soldes, récoltes) sont **déjà inclus** dans cette
base. Les fêtes de l'hégire, mobiles, sont traitées à part au §6.2, pour éviter un double
comptage.

| Profil | Calendrier | J | F | M | A | M | J | J | A | S | O | N | D | Σ |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Artisanat / tourisme | revenus (juillet et août sourcés) | 0,60 | 0,60 | 0,79 | 0,99 | 1,09 | 1,29 | **1,56** | **1,80** | 1,19 | 0,89 | 0,60 | 0,60 | 12 |
| | dépenses pro (stock avant la saison) | 0,8 | 0,9 | 1,2 | 1,4 | 1,3 | 1,1 | 1,0 | 0,9 | 0,9 | 0,9 | 0,8 | 0,8 | 12 |
| Commerce habillement | revenus (soldes, rentrée) | 1,1 | 1,2 | 0,9 | 0,9 | 0,9 | 1,0 | 1,0 | 1,2 | 1,2 | 0,9 | 0,8 | 0,9 | 12 |
| | dépenses pro | 1,2 | 0,9 | 0,9 | 0,9 | 1,0 | 1,1 | 1,2 | 1,0 | 0,9 | 0,9 | 1,0 | 1,0 | 12 |
| Librairie / fournitures | revenus (rentrée) | 0,8 | 0,8 | 0,8 | 0,8 | 0,8 | 0,8 | 1,0 | 1,6 | 2,4 | 1,0 | 0,6 | 0,6 | 12 |
| | dépenses pro (stock juin–août) | 0,8 | 0,8 | 0,8 | 0,8 | 1,0 | 1,5 | 1,8 | 1,5 | 0,8 | 0,8 | 0,7 | 0,7 | 12 |
| Santé (infirmier, laboratoire, pharmacie) | revenus (pic de grippe novembre–février) | 1,3 | 1,3 | 1,0 | 0,9 | 0,85 | 0,8 | 0,75 | 0,75 | 0,85 | 1,0 | 1,2 | 1,3 | 12 |
| | dépenses pro | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 12 |
| Oléiculture | revenus (récolte novembre–mars) | 1,7 | 1,4 | 1,0 | 0,6 | 0,5 | 0,5 | 0,5 | 0,5 | 0,6 | 0,8 | 1,6 | 2,3 | 12 |
| | dépenses pro (main-d'œuvre octobre–mars) | 1,3 | 1,1 | 1,0 | 0,8 | 0,8 | 0,8 | 0,8 | 0,8 | 0,9 | 1,2 | 1,3 | 1,2 | 12 |
| Phœniciculture (dattes) | revenus (octobre–janvier) | 1,2 | 0,8 | 0,6 | 0,6 | 0,6 | 0,6 | 0,6 | 0,6 | 0,8 | 1,6 | 2,0 | 2,0 | 12 |
| Alimentation / pâtisserie | revenus de base (Ramadan et Aïd au §6.2) | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 12 |
| Élevage ovin | revenus de base (Aïd el-Kébir au §6.2) | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 12 |
| Salarié | revenus | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 12 |
| | dépenses du ménage (été, rentrée) | 1,0 | 0,95 | 0,95 | 0,95 | 0,95 | 1,0 | 1,15 | 1,15 | 1,3 | 0,9 | 0,85 | 0,85 | 12 |
| Étudiant | revenus (jobs d'été, bourse) | 0,8 | 0,8 | 0,8 | 0,8 | 0,8 | 0,9 | 1,6 | 1,6 | 0,9 | 0,9 | 1,1 | 1,0 | 12 |
| | dépenses (rentrée, examens) | 1,0 | 1,0 | 1,0 | 1,0 | 1,1 | 0,9 | 0,7 | 0,7 | 1,6 | 1,2 | 0,9 | 0,9 | 12 |

Les dépenses **personnelles** d'un micro-entrepreneur suivent le calendrier « dépenses du ménage »
du salarié, auquel s'ajoute la couche de l'hégire.

### 6.2 Couche mobile : fêtes de l'hégire

| Événement | 2024 | 2025 | 2026 | 2027 | Fenêtres |
|---|---|---|---|---|---|
| Ramadan | 11 mars → 9 avril (**officiel**) | 1er → 30 mars (**officiel**) | ≈ 18 février → 19 mars | 8 février → 9 mars (Cité des sciences) | Avant : J−42 · pendant · après : J+90 |
| Aïd el-Fitr | 10 avril (**officiel**) | 31 mars (**officiel**) | ≈ 20 mars | 10 mars (Cité des sciences) | Avant : J−21 · après : J+90 |
| Aïd el-Adha | 16 juin (**officiel**) | 6 juin (**officiel**) | 27 mai (**officiel**) | ≈ 17 mai | Avant : J−42 · après : J+90 |

**Ordre de priorité des dates :**
1. annonce du **Mufti de la République** (`official`) ;
2. calcul astronomique publié (`astronomical`) ;
3. pour toute autre année, le **calendrier hégirien arithmétique** (`computed`). Il est validé à
   ±1 jour près contre les dates annoncées de 2024 à 2028 (test automatique).

Le système fonctionne donc **sans limite d'années**. La configuration est mise à jour à chaque
annonce officielle, et l'interface signale toute date non officielle comme « date estimée ».

**Limite connue :** une année grégorienne qui contient deux débuts de Ramadan (par exemple 2030 :
janvier et fin décembre) ne retient que le premier en mode calculé. Il faudra ajouter le second
dans la configuration le moment venu.

**Effets des événements** (provenance indiquée ; « hypothèse » = à calibrer sur données réelles) :

| Événement | Fenêtre | Profils concernés | Revenus | Dépenses | Provenance |
|---|---|---|---|---|---|
| Ramadan | Pendant | Ménages (tous profils) | — | **×1,10** sur les dépenses totales : alimentation +30 à 35 % × part alimentaire ≈ 30 % du budget | INC 2026, INS |
| Ramadan | Pendant | Alimentation / pâtisserie | ×1,50 | ×1,30 (matières) | Hypothèse |
| Aïd el-Fitr | Avant (J−21) | Commerce habillement, couture | ×1,40 | — | Hypothèse |
| Aïd el-Fitr | Avant | Ménages | — | ×1,10 (vêtements, gâteaux) | Hypothèse |
| Aïd el-Adha | Avant (J−42) | Élevage ovin | Vente concentrée : 40 à 60 % du revenu annuel des engraisseurs dans la fenêtre | ×1,50 (aliment du bétail) | Hypothèse |
| Aïd el-Adha | Avant | Ménages qui prévoient l'achat | — | **Dépense ponctuelle de 1 500 DT** (fourchette courante de 1 300 à 1 700 DT ; prix de référence de 23,8 à 27 DT/kg vif en 2026) | GIVLait, presse 2026 |
| Rentrée | Septembre | Familles avec enfants scolarisés | — | **Dépense ponctuelle de 300 à 500 DT par élève** (si le nombre d'enfants est connu, sinon coefficient de septembre) | ODC 2026 |

Les effets **multiplicatifs** modulent les coefficients mensuels. Les **dépenses ponctuelles**
(mouton, rentrée) sont des montants en dinars ajoutés au mois concerné. Elles ne sont pas
renormalisées, car ce sont de vraies sorties d'argent supplémentaires.

**Combinaison pour une année donnée :**

```
coef_m = base_m × (1 + Σ_événements (effet − 1) × part_jours_fenêtre_dans_m)
coef_m = coef_m × 12 / Σ coef         # renormalisation : Σ = 12 sur l'année
```

La renormalisation garantit l'équilibre annuel. Une fête déplace l'argent dans l'année, elle n'en
crée pas.

### 6.3 Paramètres et provenance

| Paramètre | Valeur | Provenance |
|---|---|---|
| DSCR minimal | 1,25 | Norme usuelle des prêteurs (repère < 1,25 = faiblesse) |
| Endettement total maximal | 40 % du revenu | Pratique bancaire tunisienne (ABF). **Pas un plafond BCT** |
| Taux de simulation par défaut | 25,7 % (TEG moyen microfinance, 2025) | ACM, via la presse |
| SMIG 2026 (48 h) | 554,736 DT/mois (582,400 DT en 2027) | Décret 67-2026 |
| Choc de revenus | −20 % | Hypothèse de stress |
| Choc sectoriel | −40 % sur la haute saison | Hypothèse de stress (crises du tourisme de 2015 et de 2020 comme repères qualitatifs) |
| Plancher d'échéance | 25 % de l'annuité classique | Hypothèse, justifiée par les essais contrôlés (pas de mois à zéro) |
| Défaut | ≥ 30 jours de retard | PAR30 (microfinance) ; Bâle = 90 jours |
| Tolérance de retard pour monter de palier | 7 jours | Hypothèse |
| Paliers | 300 / 700 / 1 500 / 3 000 DT (étudiants : 50 / 100 / 200) | Hypothèse (plafond légal du microcrédit : 50 000 DT, ACM 2023) |
| Juillet et août, tourisme | 13 % et 15 % des recettes annuelles | BCT/ONTT 2023, via la presse |
| Saison oléicole | 4 novembre 2026 → 31 mars 2027 (Sfax) | Commissariat régional, via la presse |
| Saison des dattes | Dès octobre (Kébili : 75 % de la production) | Ministère de l'Agriculture, via la presse |
| Pic de grippe | Décembre–février | Programme national de lutte contre la grippe |
| Hégire 2024 et 2025 | Ramadan du 11 mars au 9 avril 2024, Aïd el-Fitr le 10 avril, Aïd el-Adha le 16 juin 2024 ; Ramadan du 1er au 30 mars 2025, Aïd el-Fitr le 31 mars, Aïd el-Adha le 6 juin 2025 | Mufti de la République (officiel) |
| Hégire 2027 | Ramadan le 8 février, Aïd el-Fitr le 10 mars | Cité des sciences de Tunis (astronomique, octobre 2026) |
| Années non configurées | Calendrier hégirien arithmétique, ±1 jour (validé 2024–2028) | Algorithme tabulaire |
| Inflation | 7,0 % (2024), 5,3 % (2025), ≈ 5,5 % (2026) | INS ; FMI 6,1 % pour 2026 |
| Échéancier saisonnier | Seulement si le profil l'autorise (pas pour l'habillement, le commerce général ni les étudiants) et si le CV de la capacité ≥ 0,40 | Validé sur le panel synthétique (REPORT §10.1) |
| Soldes 2026 | Hiver : 29 janvier (8 semaines) ; été : 7 août (6 semaines) | Ministère du Commerce, loi 98-40 |
| Ramadan, ménages | +10 % des dépenses totales | INC 2026 + INS |
| Mouton de l'Aïd | 1 500 DT (1 300 à 1 700) | GIVLait, presse 2026 |
| Rentrée scolaire | 300 à 500 DT par élève | ODC 2026 |

Les valeurs « via la presse » citent une institution officielle, mais n'ont pas été lues dans le
document source. Elles sont à vérifier sur les publications originales (ONTT, INS, ministère de
l'Agriculture) avant usage réel.

## 7. C5 — Capacité saisonnière

### 7.1 Trésorerie nette mensuelle

```
trésorerie_m = revenu_moyen × coef_rev(profil, m)
             − charges_pro_moy × coef_dep_pro(profil, m)
             − dépenses_perso_moy × coef_ménage(m)
             − dettes_existantes
capacité_m   = max(0, trésorerie_m) / DSCR_MIN          # DSCR_MIN = 1,25
```

**Contrôle de cohérence :** la moyenne des `trésorerie_m` sur 12 mois doit égaler la trésorerie
moyenne du modèle non saisonnier, à 1 DT près (propriété Σ = 12).

### 7.2 Exemple de référence : Baya, artisane (2 200 DT de revenus, 900 DT de charges pro, 450 DT de dépenses perso, aucune dette)

| Mois | Coef. revenus | Coef. dépenses | Revenus | Charges pro | Trésorerie | Capacité (÷ 1,25) |
|---|---|---|---|---|---|---|
| Jan | 0,60 | 0,8 | 1 320 | 720 | 150 | 120 |
| Fév | 0,60 | 0,9 | 1 320 | 810 | 60 | 48 |
| Mar | 0,79 | 1,2 | 1 738 | 1 080 | 208 | 166 |
| Avr | 0,99 | 1,4 | 2 178 | 1 260 | 468 | 374 |
| Mai | 1,09 | 1,3 | 2 398 | 1 170 | 778 | 622 |
| Juin | 1,29 | 1,1 | 2 838 | 990 | 1 398 | 1 118 |
| Juil | 1,56 | 1,0 | 3 432 | 900 | 2 082 | 1 666 |
| Août | 1,80 | 0,9 | 3 960 | 810 | 2 700 | 2 160 |
| Sep | 1,19 | 0,9 | 2 618 | 810 | 1 358 | 1 086 |
| Oct | 0,89 | 0,9 | 1 958 | 810 | 698 | 558 |
| Nov | 0,60 | 0,8 | 1 320 | 720 | 150 | 120 |
| Déc | 0,60 | 0,8 | 1 320 | 720 | 150 | 120 |
| **Moyenne** | | | | | **850** | |

Ce tableau est hors couche de l'hégire, pour la lisibilité. La moyenne retombe exactement sur
850 DT, le disponible du modèle annuel.

**Lecture :** une échéance fixe de 114 DT est couverte en moyenne, mais **février n'offre que
48 DT de capacité**. Le modèle annuel ne voit pas ce piège.

### 7.3 Échéancier saisonnier

1. **Total dû :** celui de l'annuité classique (montant, durée, taux). Payer davantage tôt
   réduit en réalité les intérêts, donc ce total est prudent.
2. **Répartition :** chaque échéance est proportionnelle à la capacité du mois.
3. **Plancher :** chaque échéance vaut **au moins 25 % de l'annuité classique**. Aucun mois à
   zéro : les essais contrôlés montrent qu'un différé augmente le défaut.
4. **Contrôle :** pour chaque mois, échéance ≤ capacité. Sinon, le **compte de lissage** couvre
   l'écart (règle 5) ou la durée est allongée.
5. **Compte de lissage :** en haute saison, une part de l'excédent (paramètre : 10 %) est mise de
   côté pour les mois les plus creux.

**Exemple : 1 200 DT sur 12 mois à 25,7 %**, octroyés en avril, avant la saison. Annuité
classique : 114,46 DT. Total : 1 373,53 DT. Plancher : 28,62 DT.

| Mai | Juin | Juil | Août | Sep | Oct | Nov | Déc | Jan | Fév | Mar | Avr |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 101 | 181 | 270 | 350 | 176 | 91 | 29 | 29 | 29 | 29 | 29 | 61 |

Chaque échéance reste inférieure ou égale à la capacité du mois. Février (29 DT pour 48 DT de
capacité) est le mois le plus serré.

### 7.4 Tests de résistance (stress tests)

| Test | Règle | Réussite si |
|---|---|---|
| Mois le plus creux | Capacité minimale du calendrier | échéance ≤ capacité, ou compte de lissage suffisant |
| Choc de revenus | Revenus −20 % sur tous les mois | trésorerie cumulée ≥ échéances cumulées |
| **Choc sectoriel** | Revenus de haute saison −40 % (saison ratée) | trésorerie cumulée ≥ échéances cumulées sur la durée |
| Endettement total | (dettes + échéance moyenne) / revenu moyen | ≤ 40 % (pratique bancaire courante, à aligner sur la politique du prêteur) |

## 8. C6 — Moteur d'événements (déclencheurs par profil)

Chaque événement relie des **profils bénéficiaires** et des **profils fragilisés** à une
**action**, déclenchée automatiquement à une date relative à l'événement.

| Action | Effet | Condition |
|---|---|---|
| `FINANCING_WINDOW` | Fenêtre de financement **productif** signalée à l'agent et au client | Capacité suffisante sur les mois de remboursement |
| `PROTECTION_ALERT` | Alerte de surendettement ; aucune promotion du crédit | Profil fragilisé, pendant la fenêtre |
| `SAVINGS_NUDGE` | Invitation à épargner pour l'événement | 120 jours avant, pour les profils fragilisés |
| `ADAPTED_PRODUCT` | Proposition du produit adapté (§9) | Besoin lié à l'événement, capacité vérifiée |
| `POST_EVENT_WATCH` | Surveillance renforcée des remboursements | J+1 à J+90 |

**Matrice événement × profil (démo) :**

| Événement | Bénéficiaires → `FINANCING_WINDOW` (début) | Fragilisés → protection, épargne, produit adapté |
|---|---|---|
| Ramadan | Alimentation, pâtisserie, épicerie (J−42) | Salariés, étudiants, ménages : épargne à J−120, avance Ramadan plafonnée |
| Aïd el-Fitr | Habillement, couture (J−42) | Ménages : protection |
| Aïd el-Adha | Élevage ovin, bouchers (J−56) | Ménages : épargne de 1 500 DT sur 4 mois (≈ 375 DT par mois, ou moins si l'achat est partiel), protection, **aucun crédit pour acheter le mouton** |
| Rentrée (1er septembre) | Librairies, fournitures (1er juillet) | Familles salariées : allègement de septembre ; étudiants : avance sur bourse |
| Été (juin–août) | Artisanat, tourisme, traiteurs, salles des fêtes (1er avril) | — |
| Soldes d'hiver (≈ 29 janvier) et d'été (≈ 7 août) | Commerce habillement (J−42) | — |
| Récolte des olives (novembre → mars) | Oléiculteurs, huileries (1er octobre) | — |
| Récolte des dattes (octobre) | Phœniciculteurs (1er septembre) | — |
| Pic de grippe (décembre–février) | Santé (1er octobre) | — |

Les dates des soldes sont fixées chaque année par le ministère du Commerce (loi 98-40).

**Règle d'or :** un déclencheur **ouvre une fenêtre ou une protection**. Il ne donne **jamais de
points** et n'accorde **jamais rien**.

## 9. C7 — Produits adaptés par profil

| Produit | Profil | Plafond | Remboursement |
|---|---|---|---|
| Crédit saisonnier productif | Micro-entrepreneur | min(palier, capacité saisonnière, stress réussi) | Échéancier saisonnier (§7.3) |
| Crédit classique allégé | Salarié | Endettement total ≤ 40 % et DSCR ≥ 1,25 **chaque mois**, y compris septembre et les mois de fête | Mensualité réduite aux mois chargés, compensée sur les mois légers |
| Avance sur bourse | Étudiant boursier | ≤ 50 % de la tranche de bourse attendue | Prélèvement automatique à l'arrivée de la tranche |
| Avance d'événement (Ramadan, rentrée) | Salarié | Montant tel que le DSCR des 3 mois suivants reste ≥ 1,25 (≈ 150 DT au SMIG) | 3 prélèvements sur les salaires suivants |
| Épargne d'abord | Tous ; **seul parcours** pour les sans-emploi | — | Objectif d'épargne lié au prochain événement ou au palier visé |

## 10. C8 — Score comportemental et échelle progressive

- **Mise à jour à chaque échéance :**
  - part des échéances payées à l'heure ;
  - retard maximal en jours ;
  - nombre de retards de plus de 7 jours.
- **Paliers** (micro-entrepreneur et salarié) : 300 → 700 → 1 500 → 3 000 DT.
  - Pour l'étudiant : 50 → 100 → 200 DT.
- **Monter d'un palier :** prêt précédent soldé, 100 % des échéances à l'heure, aucun retard de
  plus de 7 jours.
- **Redescendre d'un palier :** un retard de 30 jours ou plus, ce qui correspond à la
  **définition du défaut** (PAR30).
- **Montant accessible** = min(palier, capacité saisonnière, résultat des stress tests).
- **Régularité alimentée par les remboursements** (implémentée) : avec au moins 3 échéances
  échues, régularité = 50 % wallet + 50 % part des échéances payées dans la tolérance de 7 jours.
- **Fenêtre de 12 mois** pour les incidents. Un défaut récent donne l'alerte W17 et l'orientation
  **R3**. Des retards récents donnent W17 et R2. Un défaut ancien n'agit plus que sur le palier.
- **Source :** `module_gateway.get_repayment_history(user_id)` dès qu'OrderFund l'expose. Avant
  cela, historique simulé (`is_mock`). Une erreur réelle n'est jamais remplacée par la simulation.
- Le score de profil intègre le comportement par la caractéristique « régularité des
  paiements », mise à jour avec les remboursements réels.

## 11. C9 — Alertes et orientation

Les alertes existantes W1 à W10 sont conservées. Nouvelles alertes :

| Code | Condition |
|---|---|
| W11_RAMADAN_ORIGINATION | Demande pendant le Ramadan : revue renforcée (prêts de ce mois 10–15 % plus souvent en défaut, Turquie) |
| W12_OUTSIDE_WINDOW | Financement demandé hors de la fenêtre favorable du profil |
| W13_SECTOR_STRESS_FAIL | Le choc sectoriel n'est pas supporté |
| W14_LADDER_EXCEEDED | Montant demandé supérieur au palier actuel |
| W15_EVENT_OVERINDEBTEDNESS | Profil fragilisé, demande pendant la fenêtre d'un événement |
| W16_PROFILE_MISMATCH | Profil déclaré incohérent avec les flux |
| W17_REPAYMENT_INCIDENT | Défaut (≥ 30 jours) dans les 12 derniers mois → R3 ; ou retards au-delà de 7 jours → R2 |

**Orientation** (matrice METHODOLOGIE §7) : R1 revue standard, R2 revue approfondie, R3 compléter
ou consolider. Les alertes **W1, W2, W5, W11, W13, W15** relèvent R1 en R2 au minimum. Un profil
`SANS_EMPLOI` est toujours en R3 pour un crédit.

## 12. C10 et C11 — Vues, transparence et mises à jour

### 12.1 Vues

| Champ | Client | Agent partenaire | Régulateur / audit |
|---|---|---|---|
| Score, bande, fiabilité | ✓ | ✓ | ✓ |
| Motifs (2 à 4, en mots, sans chiffres) | ✓ | ✓ | ✓ |
| Points par critère, tranches, contributions | — | ✓ | ✓ |
| Fenêtre favorable, palier actuel et suivant, produit adapté | ✓ | ✓ | ✓ |
| Capacité mensuelle, échéancier, stress tests | Échéancier proposé seulement | ✓ | ✓ |
| Alertes W1 à W16, orientation R1–R3 | — | ✓ | ✓ |
| Droits : corriger, ajouter une preuve, demander une revue humaine | ✓ | — | — |
| Méthodologie, calendriers, version | — | Version | ✓ complet |

### 12.2 Mises à jour

| Déclencheur | Recalcul |
|---|---|
| Nouvelle opération, correction, preuve validée | Score, fiabilité, alertes |
| Changement de mois | Capacité saisonnière, déclencheurs |
| Échéance payée ou en retard | Score comportemental, palier, alertes |
| Recalcul complet mensuel | Tout ; aucun score de plus de 31 jours |
| Nouvelle année ou annonce du Mufti | Couche hégire et renormalisation des calendriers |
| Recalibrage sur données réelles | Nouvelle version, validation, piste d'audit |

Personne ne modifie les points à la main. On corrige la donnée, et le système recalcule.

**Implémentation (C11) : mise à jour par empreinte.**
- Les autres modules ne peuvent pas notifier le scoring : il n'y a pas d'appels croisés entre
  modules.
- Chaque lecture **recalcule** le score (calcul déterministe et instantané) et compare
  l'empreinte SHA-256 du résultat à celle de la version enregistrée. L'empreinte couvre la note,
  la fiabilité, la trésorerie, les facteurs, les alertes, la version du moteur et celle de la
  configuration.
- Une **nouvelle version** est enregistrée seulement si quelque chose a changé (opération,
  preuve, remboursement, fenêtre d'événement, version) ou si la dernière a plus de 31 jours.
  Sinon, le même `score_id` est rendu.
- La lecture via le gateway reste **en lecture seule** et toujours à jour.
- **Recalcul en masse** : `python -m app.modules.scoring.refresh`, à lancer chaque mois et après
  chaque annonce du Mufti ou recalibrage. La commande produit un rapport, et tout échec est
  signalé (code de sortie 1).
- **Historique** : `GET /api/scoring/{user_id}/history`, qui constitue la piste d'audit.

### 12.3 Implémentation des trois vues

| Vue | Accès | Implémentation |
|---|---|---|
| Client | Propriétaire du compte | `GET /client-view`, `POST /seasonal-plan`, routes historiques **expurgées** ; page `/scoring` |
| Agent | Partenaire, **dossier soumis seulement** | `views.agent_view()` → schéma typé `AgentView`, lu par OrderFund via `module_gateway` (pas de route publique) |
| Régulateur / audit | Rôles PARTNER et ADMIN (en production : un rôle auditeur dédié) | `GET /api/scoring/audit` → `AuditView` : versions, grille, poids, bandes, matrice d'orientation, catalogue W1–W17, calendriers (contrôle Σ = 12), dates de l'hégire avec statut, paramètres, métriques de validation, documents. **Aucune donnée personnelle** (testé). Page `/scoring/audit`. |

## 13. Plan d'implémentation étape par étape

| Étape | Contenu | Fichiers (module scoring uniquement) | Fin d'étape |
|---|---|---|---|
| **E1** | Configuration : profils, calendriers, dates de l'hégire, événements, paramètres ; validation Σ = 12 au chargement | `backend/ml/scoring/config/*.json`, `app/modules/scoring/calendar.py` | Tests T1, T2 |
| **E2** | Profil client : type, métier, détection par les flux, W16 | `profiles.py` | T3 |
| **E3** | Capacité saisonnière, échéancier, compte de lissage, stress tests | `seasonal_capacity.py`, extension de `affordability.py` | T4 à T8 |
| **E4** | Moteur d'événements et déclencheurs | `events.py` | T9, T10 |
| **E5** | Produits adaptés par profil | `products.py` | T11, T12 |
| **E6** | Score comportemental et échelle (remboursements simulés en attendant OrderFund) | `behaviour.py` | T13, T14 |
| **E7** | Alertes W11 à W16, orientation mise à jour | `ai_engine.py`, `service.py` | T15 |
| **E8** | Vues client / agent et API | `router.py`, `schemas.py` | T16, T17 |
| **E9** | Frontend client : motifs sans chiffres, fenêtre, palier, échéancier, droits | `frontend/features/scoring/` | typecheck, lint, E2E |
| **E10** | Validation synthétique saisonnière, audit d'équité, documentation, retrait des mentions de marques | `backend/ml/scoring/` | REPORT, MODEL_CARD |

API prévue, propre au module : `GET /api/scoring/{user_id}/client-view` ·
`GET /api/scoring/{user_id}/capacity?from=AAAA-MM&months=12` · `GET /api/scoring/{user_id}/events` ·
`GET /api/scoring/calendar?profile=…&year=…`. `POST /api/scoring/affordability` est étendu (type
de produit, échéancier saisonnier). Le contrat `ScoreResult` partagé reste inchangé : la vue client
renvoie une version **expurgée** (contributions à `null`, explications sans chiffres).

## 14. Tests d'acceptation mesurables

| # | Test | Attendu |
|---|---|---|
| T1 | Σ des coefficients de chaque calendrier, avant et après la couche hégire | 12,00 ± 0,01 |
| T2 | Fête à cheval sur deux mois | Effet réparti au prorata des jours |
| T3 | Ventes régulières chez un `SANS_EMPLOI` | Bascule en `MICRO_ENTREPRENEUR`, W16 levée si incohérence |
| T4 | Moyenne des trésoreries mensuelles = trésorerie annuelle | Écart ≤ 1 DT |
| T5 | Échéancier saisonnier | Total = total de l'annuité ; chaque échéance ≥ 25 % de l'annuité ; ≤ capacité, ou lissage suffisant |
| T6 | Score de profil calculé en juillet et en janvier, mêmes données | Écart = 0 |
| T7 | Choc sectoriel −40 % | W13 si la trésorerie cumulée < échéances cumulées |
| T8 | DSCR mensuel | ≥ 1,25 chaque mois pour un prêt jugé confortable |
| T9 | Aïd el-Adha pour un éleveur, puis pour un salarié | `FINANCING_WINDOW` pour l'éleveur ; `PROTECTION_ALERT` pour le salarié |
| T10 | Un déclencheur modifie-t-il le score ? | Jamais |
| T11 | `SANS_EMPLOI` sans activité | Aucun produit de crédit, épargne seulement, R3 |
| T12 | Avance Ramadan au SMIG (554,736 DT) | DSCR des 3 mois suivants ≥ 1,25 |
| T13 | 100 % à l'heure, prêt soldé | Palier +1 |
| T14 | Retard ≥ 30 jours | Palier −1, défaut enregistré |
| T15 | Demande pendant le Ramadan | W11 et orientation au moins R2 |
| T16 | Vue client | Aucun point, aucune tranche, aucune contribution, aucune alerte W |
| T17 | Équité : profils différents, même régularité relative à leur calendrier | Même score de profil ; impact disparate genre ≥ 0,8 |

## 15. Dépendances à demander aux camarades (sans modifier leurs fichiers)

| Besoin | Module | Proposition |
|---|---|---|
| Séries mensuelles des revenus et dépenses (12 derniers mois) | Sawti Pay (membre 3) | Champs optionnels `monthly_income_series` et `monthly_expense_series` (liste `{month, millimes}`) dans `FinancialSummary` |
| Type de profil et métier | Profil utilisateur | `profile_type` et `occupation` dans `BusinessProfile` |
| Historique des remboursements (échéances, retards) | OrderFund (membre 4) et le prêteur | Contrat `RepaymentHistory` |
| Vue agent dans le dossier partenaire | OrderFund (membre 4) | Lecture via `module_gateway` d'une fonction `get_scoring_agent_view(user_id)` |

**Déjà prêt côté scoring :** `views.agent_view(user_id, today, request)` renvoie la vue agent complète. Il suffit qu'OrderFund l'appelle via `module_gateway`.

**En attendant :** des données simulées clairement signalées (`is_mock`), et le mode non saisonnier
comme repli si les séries manquent. Un repli ne remplace jamais silencieusement une erreur réelle.

## 16. Limites et hypothèses

- Les calendriers par profil et les effets des fêtes sont des **hypothèses**. Le **sens** d'un
  effet peut s'inverser selon la population (Turquie et Pakistan). Il faut calibrer sur les
  données réelles et les tableaux mensuels officiels (ONTT pour le tourisme, par exemple).
- Les dates de l'hégire 2026 (sauf l'Aïd el-Adha), 2027 et les années calculées sont **estimées**. Seule l'annonce officielle fait foi.
- Les seuils (DSCR 1,25, plancher 25 %, paliers, retards de 7 et 30 jours, choc −40 %, endettement
  40 %) sont des valeurs usuelles, **à aligner sur la politique du prêteur**.
- L'architecture juridique (qui prête, sous quel superviseur, base légale du prélèvement à la
  source, consultation de la Centrale des risques) est à valider avec le partenaire et un juriste.
- Aucune métrique n'est présentée comme réelle tant qu'aucun remboursement réel n'a été observé.

## 17. Sources principales

Les fondements sont dans METHODOLOGIE §9. Sources propres à cette conception :
- Bâle, approche « through-the-cycle » et procyclicité :
  https://link.springer.com/10.1007/978-3-319-56261-2_10 ·
  https://www.eba.europa.eu/sites/default/files/documents/10180/16166/6cd73c1e-68d6-4494-bd2b-fa55829d764e/CEBS%20position%20paper%20on%20a%20countercyclical%20capital%20buffer.pdf
- Coefficients saisonniers de moyenne 1 (X-11/X-13) :
  https://www.abs.gov.au/websitedbs/d3310114.nsf/home/time+series+analysis:+seasonal+adjustment+methods
- Fêtes mobiles (Ramadan) dans X-13 :
  https://www.census.gov/data/software/x13as/genhol/holiday-regressors.html ·
  https://christophsax.github.io/seasonalbook.content/31-holidays.html
- Effets du calendrier islamique (Banque du Pakistan) : https://www.sbp.org.pk/repec/sbp/wpaper/wp02.pdf
- DSCR ≥ 1,25 : https://farms.extension.wisc.edu/articles/repayment-and-replacement-capacity ·
  https://fcc-fac.ca/en/knowledge/farm-finance-debt-service-coverage-ratio
- Microcrédit ajusté à la saisonnalité (essai au Bangladesh) :
  https://www.ide.go.jp/English/Publish/Reports/Dp/460.html ; différé et défaut (Madagascar) :
  https://www.researchgate.net/publication/318178030_Can_flexible_agricultural_microfinance_loans_limit_the_repayment_risk_of_low_diversified_farmers_R_Weber_O_Musshoff
- Prêts accordés pendant le Ramadan (Turquie) :
  https://www.aeaweb.org/conference/2018/preliminary/paper/ZrYbDAK2 ; prêts islamiques et Ramadan
  (Pakistan) : https://ideas.repec.org/a/eee/jbfina/v44y2014icp141-159.html ; Aïd et microfinance
  (Ghana) : https://arxiv.org/html/2410.13100 ; défauts après l'Aïd (Indonésie) :
  https://en.tempo.co/read/1997096/post-eid-spike-in-paylater-and-online-loan-defaults-what-risks-lie-ahead
- SMIG 2026 :
  https://businessnews.com.tn/2026/04/30/tunisie-le-smig-revu-a-la-hausse/1399410/ ; rentrée :
  https://businessnews.com.tn/2026/09/10/rentree-scolaire-jusqua-500-dinars-par-eleve-selon-les-estimations-de-lodc/1417812/ ;
  soldes : https://africanmanager.com/?p=558655 ·
  https://www.tuniscope.com/article/437899/societe/actualites/soldes-d-ete-en-tunisie-c-est-parti-pour-six-semaines-de-reductions-051309
- Dates officielles et paramètres tunisiens :
  Aïd el-Adha (Mufti) https://www.lapresse.tn/2026/05/16/le-mufti-de-la-republique-annonce-la-date-de-laid-al-adha/ ·
  Aïd el-Fitr (astronomique) https://fr.allafrica.com/stories/202603130577.html ·
  prix de référence du mouton https://businessnews.com.tn/2026/05/08/aid-el-kebir-2026-les-prix-de-reference-des-moutons-fixes-entre-238-et-27-dinars-kg/1400659/ ·
  fourchette 1 300–1 700 DT https://www.webdo.tn/fr/actualite/national/aid-les-prix-des-moutons-entre-1-300-et-1-700-dinars/397637/ ·
  Ramadan +30–35 % (INC) https://ramadanescom.communicationsdays.com/2026/03/06/ramadan-2026-le-magasin-physique-domine-toujours-les-habitudes-dachat-en-tunisie-2/ ·
  oléiculture Sfax https://www.tunisienumerique.com/campagne-oleicole-2026-2027-sfax-attend-275-000-tonnes-dolives-video/ ·
  dattes https://fr.allafrica.com/stories/202510280585.html ·
  grippe https://fr.allafrica.com/stories/202510200417.html ·
  tourisme (nuitées) https://www.destinationtunisie.info/indicateurs-touristiques-au-20-juillet-2025-le-dg-de-lontt-annonce-des-resultats-en-progression/ ·
  microcrédit (plafond 50 000 DT) https://afriquecredit.com/tunisie-microcredit.htm
- Systèmes proches (briques isolées) : https://help.shopify.com/en/manual/finance/shopify-capital/united-states ·
  https://www.findevgateway.org/sites/default/files/publications/files/how_m-shawri_works_-_the_story_so_far.pdf ·
  https://www.gsma.com/solutions-and-impact/connectivity-for-good/mobile-for-development/programme/agritech/ai-driven-smallholder-farmer-lending-in-africa-insights-from-apollo-agriculture/
