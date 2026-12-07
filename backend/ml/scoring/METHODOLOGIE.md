# TrustScore — fondements méthodologiques

Ce document justifie chaque choix du moteur à partir des pratiques reconnues du risque de crédit :
banque de détail, microfinance et réglementation. Les sources sont citées au §9.
[SCORING_CRITERIA.md](SCORING_CRITERIA.md) donne les valeurs exactes ;
[MODEL_CARD.md](MODEL_CARD.md) décrit la gouvernance.

## 1. Quelle question le score doit-il trancher ?

L'analyse de crédit répond à cinq questions classiques, les **5 C**. Un score unique ne peut pas
toutes les traiter : TrustScore les répartit entre plusieurs sorties distinctes.

| « C » | Question | Où c'est traité | Pourquoi là |
|---|---|---|---|
| **Character** (comportement) | Paie-t-il ce qu'il doit ? | Score : régularité des paiements, stabilité, historique | Mesure le comportement observé, jamais la réputation ni le réseau |
| **Capacity** (capacité) | Peut-il payer ? | Score (marge, poids des dettes) **et** `/affordability` (mensualité réelle, stress test) | La capacité dépend du montant demandé : elle exige un calcul séparé |
| **Capital** (fonds propres) | Peut-il absorber un choc ? | Score : épargne en mois de dépenses | Coussin de résilience |
| **Collateral** (garanties) | Que se passe-t-il en cas d'échec ? | Hors score : la commande financée (OrderFund) | Un parrainage n'est pas une caution. Le financement adossé à une commande se rembourse par le paiement du client. |
| **Conditions** (contexte) | Le contexte est-il favorable ? | Stabilité des revenus (saisonnalité du secteur) et stress test | Le secteur n'entre pas dans le score, pour éviter un proxy discriminant |

S'y ajoute une sixième dimension, propre aux personnes sans historique bancaire : **la fiabilité
des données**. Deux profils notés 76 ne se valent pas si l'un repose sur douze mois d'opérations
vérifiées et l'autre sur un mois de déclarations orales.

## 2. Le bon type de modèle selon les données disponibles

| Situation | Modèle adapté | Référence |
|---|---|---|
| Aucun historique de remboursement : lancement d'un nouveau produit ou d'un nouvel établissement | **Grille experte** : points fixés par le raisonnement financier, monotones et explicables | CGAP (Schreiner) : une grille experte se construit sans historique, mais elle classe moins bien qu'une grille statistique |
| Historique partiel | Grille **hybride** : structure experte, points recalibrés sur les premiers défauts | Bannock / CGAP |
| Historique suffisant (plusieurs centaines de défauts) | **Grille statistique** : découpage en tranches, WoE, régression logistique, mise à l'échelle en points | Siddiqi, *Credit Risk Scorecards* |

TrustScore suit ce chemin.
- **En production aujourd'hui :** une grille experte par tranches.
- **Hors ligne :** la même chaîne en version statistique (§6) est prête à être réentraînée sur les
  remboursements réels de l'établissement partenaire.
- On ne remplace la grille experte que si la grille statistique la surpasse sur un échantillon
  hors temps.

## 3. Définition du défaut (variable cible)

| Référence | Définition |
|---|---|
| Bâle (banques) | Retard de plus de 90 jours sur une obligation significative, ou paiement intégral improbable |
| Microfinance | PAR30 : encours en retard de plus de 30 jours. C'est l'indicateur de portefeuille usuel. |
| **TrustScore (à valider avec le prêteur partenaire)** | **Défaut = au moins 30 jours de retard cumulés dans les 12 mois suivant l'octroi.** Ce seuil est plus prudent que celui de Bâle, adapté à des prêts courts de microfinance. Une analyse de sensibilité à 60 et 90 jours est à prévoir. |

Le score n'estime pas aujourd'hui de probabilité de défaut : `estimated_default_probability = null`.
On ne pourra calculer une perte attendue **EL = PD × LGD × EAD** qu'après étalonnage sur des défauts
réels.
- **PD** : probabilité de défaut.
- **LGD** : part perdue en cas de défaut.
- **EAD** : montant exposé.

Cette perte attendue sert ensuite à la tarification et au provisionnement. Ces étapes relèvent du
prêteur, pas du wallet.

## 4. Analyse de capacité : la méthode microfinance

Chez un micro-entrepreneur, la trésorerie de l'entreprise et celle du ménage se mélangent. Les
manuels de microfinance (MicroSave, FAO/RFILC) analysent donc **l'unité ménage–entreprise** :

```
excédent net mensuel = revenus (activité + autres)
                     − charges professionnelles
                     − dépenses du ménage
                     − échéances de dettes existantes
capacité de remboursement = excédent net × coefficient de prudence (≈ 50 %)
```

TrustScore applique ce schéma tel quel.
- **Le score** utilise la marge (excédent ÷ revenu) et le poids des dettes.
- **`/affordability`** applique les règles suivantes :
  - Le prêt est « confortable » si l'échéance représente au plus 50 % de l'excédent net.
  - Un stress test est appliqué : revenus −20 %.
  - Le montant maximal est l'annuité inverse.
  - Un repère prudentiel limite les dettes à **40 % du revenu au total**.

Le repère de 40 % est une **pratique bancaire courante**. Ce n'est pas un plafond réglementaire
de la BCT : je n'en ai trouvé aucun. Il est configurable et doit être aligné sur la politique du
prêteur partenaire.

## 5. Grille experte v2 : construction

Règles de construction, reprises des bonnes pratiques des grilles statistiques :

1. **Tranches plutôt que formules.** Chaque caractéristique est découpée en tranches. Chaque
   tranche rapporte un nombre de points fixe. La grille peut ainsi être imprimée, lue et
   contestée par un agent de crédit ou par le client.
2. **Monotonie.** Une meilleure valeur ne rapporte jamais moins de points. C'est une exigence
   d'explicabilité et d'équité.
3. **Plafond par caractéristique = son poids.** Il y a 6 caractéristiques pour 100 points.
4. **Valeur manquante.** La caractéristique est retirée du total possible. Le score devient alors
   `100 × points obtenus ÷ points possibles`. L'inconnu n'est ni récompensé ni pénalisé : il
   baisse la fiabilité.
5. **Codes motifs (reason codes).** Pour chaque caractéristique, on calcule les points manquants
   par rapport au maximum. Les deux écarts les plus importants deviennent les **principaux axes
   d'amélioration** communiqués au client. C'est la pratique des « motifs de refus » en crédit
   à la consommation, mais tournée vers l'action.
6. **Contribution affichée** = points obtenus moins la moitié du maximum, ramenés sur 100. On
   garde ainsi l'identité « 50 + Σ contributions = score ».

## 6. Grille statistique (hors ligne) : la méthode Siddiqi

Elle est prête à être réentraînée sur les données réelles.

1. **Découpage fin**, puis **regroupement** en tranches de risque distinctes.
2. **WoE** (*Weight of Evidence*) par tranche : `WoE = ln(%bons ÷ %mauvais)`.
3. **IV** (*Information Value*) par caractéristique : `IV = Σ (%bons − %mauvais) × WoE`.
   - IV < 0,02 : la caractéristique est inutile et on l'écarte.
   - 0,02 à 0,1 : faible.
   - 0,1 à 0,3 : moyenne.
   - IV > 0,3 : forte.
   - IV > 0,5 : suspecte, à vérifier pour détecter une fuite de données.
4. **Régression logistique** sur les WoE.
5. **Mise à l'échelle** en points :
   `points = offset + facteur × ln(cote)`, avec `facteur = PDO ÷ ln 2`.
   - Le PDO (*points to double the odds*) est le nombre de points qui double la cote bons/mauvais.
   - Les points de chaque tranche s'obtiennent en répartissant l'offset et en multipliant la WoE
     par le coefficient et par le facteur.
6. **Validation.**
   - **Discrimination :** AUC, Gini, KS.
   - **Étalonnage :** taux de défaut observé contre prévu, par bande.
   - **Stabilité :** PSI pour le score, CSI pour chaque caractéristique.
   - **Équité :** impact disparate par genre et par région.

## 7. De la note à l'orientation de revue (jamais une décision)

Le partenaire reçoit une **orientation de revue**, pas un accord ni un refus. Elle combine la
bande de score, la fiabilité et les alertes :

| | Fiabilité élevée (≥ 0,70) | Fiabilité moyenne (0,40 à 0,70) | Fiabilité faible (< 0,40) |
|---|---|---|---|
| **Bande A ou B (≥ 60)** | R1 — Revue standard | R2 — Revue approfondie | R3 — Compléter le dossier |
| **Bande C (40 à 60)** | R2 — Revue approfondie | R2 — Revue approfondie | R3 — Compléter le dossier |
| **Bande D (< 40)** | R3 — Consolidation conseillée | R3 — Consolidation conseillée | R3 — Compléter le dossier |
| **Pas de score** | R3 — Compléter le dossier | R3 — Compléter le dossier | R3 — Compléter le dossier |

**Relèvement :** une alerte de capacité (W1 endettement, W2 trésorerie négative) ou une anomalie
documentaire (W5) fait passer R1 à **R2 au minimum**. L'agent peut toujours déroger en motivant sa
décision. Le taux de dérogation est suivi (fiche modèle §10).

## 8. Ce que le système refuse de faire, et pourquoi

| Refus | Justification |
|---|---|
| Décider seul | Le score informe, un humain décide. C'est le principe de supervision humaine des principes ICCR et Banque mondiale. |
| Noter le réseau social ou la popularité | Ce n'est pas une mesure de capacité. Cela favorise les personnes déjà favorisées. |
| Utiliser genre, âge, région ou secteur | Discrimination directe ou par proxy. Ces données servent seulement à l'audit. |
| Pénaliser l'absence de preuve dans le score | L'audit S5c a montré que cela pénalise les femmes et les profils ruraux, sans meilleure prédiction. La preuve va à la fiabilité. |
| Inventer une probabilité de défaut | Sans défauts observés, toute PD serait fictive. |

## 9. Sources

- N. Siddiqi, *Credit Risk Scorecards* (2006) et *Intelligent Credit Scoring* (2017) :
  découpage, WoE/IV, mise à l'échelle. Extrait SAS :
  https://support.sas.com/content/dam/SAS/support/en/books/intelligent-credit-scoring/69286_excerpt.pdf
- Seuils d'IV et stabilité de population : https://arxiv.org/pdf/2303.01227
- M. Schreiner, CGAP, *Scoring: The Next Breakthrough in Microcredit?* (2003) :
  https://cgap.org/sites/default/files/researches/documents/CGAP-Occasional-Paper-Scoring-The-Next-Breakthrough-in-Microcredit-Jan-2003.pdf
- CGAP, *IT Innovation Series — Credit Scoring* (2004) :
  https://findevgateway.org/sites/default/files/publications/files/mfg-en-paper-cgap-it-innovation-series-credit-scoring-2004.pdf
- MicroSave, *Toolkit for Individual Lending* (capacité de remboursement) :
  https://www.findevgateway.org/sites/default/files/publications/files/mfg-en-toolkit-microsave-toolkit-for-individual-lending-for-credit-officers-nov-2007.pdf
- FAO / RFILC, analyse du ménage et de l'entreprise :
  https://www.rfilc.org/wp-content/uploads/2020/08/1151506112716_Doc_3_1__Loan_Analysis___Understanding_HH_business.pdf
- MicroSave, *Design Considerations for Credit Scorecard for MSME Financing* :
  https://www.microsave.net/wp-content/uploads/2018/10/BN_143_Design_Considerations_for_Credit_Scorecard_for_MSME_Financing.pdf
- Comité de Bâle, définition du défaut : https://www.bis.org/fsi/fsisummaries/pta.pdf
- ABF Tunisie, crédits aux particuliers (pratique des 40 % du revenu) :
  https://www.abf.tn/wp-content/uploads/2021/03/4-TB.Chapitre-IV.pdf
- BCT, circulaire 2024-01 (40 % = pondération de risque du crédit à la consommation, pas une
  quotité) : https://www.bct.gov.tn/bct/siteprod/documents/Cir_2024_01_fr.pdf
- Banque mondiale / ICCR, usage responsable de la technologie dans l'information sur le crédit :
  https://openknowledge.worldbank.org/entities/publication/121c8dcd-6313-5612-b302-cd140d11ff41
