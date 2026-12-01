# Nombro serveur complet — changements du 30 novembre 2026

- Assemblage des dernières versions serveur, catalogue, compte administrateur,
  formulaires de mot de passe par e-mail, historique et mode de secours hors ligne.
- L’installation sur une base existante crée une sauvegarde complète, exécute les
  migrations et conserve les comptes, produits, photos et la clé de session.
- Ajout d’un démarrage interactif du premier administrateur et promotion guidée
  d’un compte existant si la base n’a pas d’administrateur actif.
- Le premier compte `@amopi.net` créé par l’installateur reçoit les 18 produits et
  leurs photos. La création web et l’activation des nouveaux comptes `@amopi.net`
  conservent le même comportement.
- L’installateur configure le service réseau et trois minuteries : sauvegarde
  complète chaque jour à 13 h, snapshots des prix chaque jour à 2 h, vérification
  des pages concurrentes chaque lundi à 13 h 30.
- Les unités systemd utilisent des chemins absolus échappés, ce qui évite les
  erreurs liées aux espaces et accents du chemin Téléchargements.
- Ajout du catalogue de 18 produits illustrés et du relevé comparatif daté du
  27 novembre 2026. Voir `RAPPORT-CHANGEMENTS.md` et `comparatif-prix.csv` pour
  les tarifs connus, les URL sources et les éléments à confirmer. Les sept liens trouvés uniquement sur des pages de
  catégorie ont été laissés vides dans Nombro; 20 URL produit directes restent actives.

La collecte de prix fournisseur par API/EDI et le choix automatique du meilleur
prix d’achat ne font pas partie de cette version. Le vérificateur hebdomadaire
ne met à jour que les tarifs concurrents déjà associés à une URL produit et dont
le code et la base HT/TTC sont reconnus sans ambiguïté.
