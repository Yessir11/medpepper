# Skills d'Hermes — outils du dialogue

Un skill = un outil que le modèle peut appeler, exécuté **côté serveur**, jamais
sur le robot. Chaque outil renvoie du JSON et écrit dans le journal d'accès.

Principe : Hermes ne « devine » pas le dossier du patient, il le lit. C'est la
différence mesurable avec la version de base (Rasa, questions identiques pour tous).

## Lecture (sans effet de bord)

| Outil | Entrée | Sortie |
|---|---|---|
| `lire_dossier` | `patient_id` | allergies, antécédents, traitements en cours |
| `lire_mesures` | `patient_id`, `type?` | dernières valeurs, statut hors norme, courbe |
| `lire_agenda` | `medecin_id`, `jour?` | consultations du jour, prochain patient |
| `resumer_patient` | `patient_id` | résumé 30 s : dernière visite, traitements, allergies, analyses |
| `lire_resultats_bilan` | `session_id` | scores bruts, temps de réponse, réponses au questionnaire |

## Décision (pendant le bilan)

| Outil | Entrée | Sortie |
|---|---|---|
| `choisir_exercice` | `session_id` | code d'exercice adapté au dossier et à ce que le patient a dit |
| `question_suivante` | `session_id` | question suivante du questionnaire bien-être |
| `proposer_question` | `theme` | question générée — **contrôlée par le serveur avant affichage** |

## Écriture (toujours en brouillon)

| Outil | Entrée | Effet |
|---|---|---|
| `enregistrer_note` | `patient_id`, `consultation_id`, `contenu` | note au statut `brouillon`, relisible et supprimable |
| `brouillon_compte_rendu` | `patient_id`, `consultation_id`, `debrief` | compte rendu `brouillon` |
| `journaliser` | `action`, `patient_id?` | ligne dans `JOURNAL_ACCES` (qui, quoi, quand) |

## Règles non négociables

1. **Rien n'est écrit au dossier sans validation du médecin.** Tous les outils
   d'écriture produisent un `brouillon` ; seul un geste explicite du médecin
   (UC27) fait passer le statut à `validé`.
2. **Les questions générées sont filtrées** avant d'atteindre la tablette : le
   serveur vérifie le thème, la longueur et l'absence de contenu médical assertif.
3. **Tout appel est journalisé**, y compris les lectures : c'est ce qui permet de
   répondre à « qui a consulté ce dossier ».
4. Aucun outil ne renvoie de donnée nominative inutile : on renvoie ce que la
   question demande, pas le dossier entier.
