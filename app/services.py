"""Logique métier : dimanches, matrice du planning, génération automatique, initialisation."""
import calendar
import logging
import random
from collections import defaultdict
from dataclasses import dataclass, field
import json
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional, Set, Tuple

from sqlalchemy import func, inspect, text
from sqlalchemy.orm import Session, joinedload

from . import config, models
from .database import engine
from .security import hash_password

log = logging.getLogger("planning")

MOIS_FR = [
    "", "Janvier", "Février", "Mars", "Avril", "Mai", "Juin",
    "Juillet", "Août", "Septembre", "Octobre", "Novembre", "Décembre",
]
MOIS_COURTS = ["", "janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]
JOURS_FR = ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"]

ROLES_PAR_DEFAUT = [
    "Prière des STAR",
    "Modération",
    "Sainte Cène & Offrandes",
    "Prédication ou Exhortation",
    "Témoignage",
]


# ---------------------------------------------------------------------------
# Dates
# ---------------------------------------------------------------------------
def bornes_mois(annee: int, mois: int):
    return date(annee, mois, 1), date(annee, mois, calendar.monthrange(annee, mois)[1])


def dimanches_du_mois(annee: int, mois: int) -> List[date]:
    return [
        date(annee, mois, semaine[calendar.SUNDAY])
        for semaine in calendar.monthcalendar(annee, mois)
        if semaine[calendar.SUNDAY] != 0
    ]


def aujourdhui() -> date:
    """La date du jour à Paris (le serveur Vercel tourne en UTC : à 0 h 30 un dimanche, il serait encore samedi)."""
    from datetime import datetime as _dt
    from zoneinfo import ZoneInfo
    return _dt.now(ZoneInfo("Europe/Paris")).date()


def prochain_dimanche(depuis: Optional[date] = None) -> date:
    depuis = depuis or aujourdhui()
    return depuis + timedelta(days=(6 - depuis.weekday()) % 7)


def mois_voisins(annee: int, mois: int):
    prec = (annee - 1, 12) if mois == 1 else (annee, mois - 1)
    suiv = (annee + 1, 1) if mois == 12 else (annee, mois + 1)
    return prec, suiv


def nom_complet(membre: models.Membre) -> str:
    return f"{membre.prenom} {membre.nom}" if membre.prenom else membre.nom


# ---------------------------------------------------------------------------
# Requêtes communes
# ---------------------------------------------------------------------------
def roles_ordonnes(db: Session, eglise_id: int) -> List[models.Role]:
    return (
        db.query(models.Role)
        .filter(models.Role.eglise_id == eglise_id)
        .order_by(models.Role.ordre.asc(), models.Role.id.asc())
        .all()
    )


def membres_ordonnes(db: Session, eglise_id: int) -> List[models.Membre]:
    return (
        db.query(models.Membre)
        .options(joinedload(models.Membre.roles))
        .filter(models.Membre.eglise_id == eglise_id,
                (models.Membre.archive.is_(None)) | (models.Membre.archive.is_(False)))
        .order_by(models.Membre.nom.asc(), models.Membre.prenom.asc())
        .all()
    )


# ---------------------------------------------------------------------------
# Matrice d'affichage
# ---------------------------------------------------------------------------
@dataclass
class Cellule:
    date: date
    noms: List[str] = field(default_factory=list)
    quota: int = 1
    indisponibles: List[str] = field(default_factory=list)  # planifiés alors qu'ils se sont déclarés indisponibles

    @property
    def en_trop(self) -> int:
        return max(0, len(self.noms) - self.quota)

    @property
    def manque(self) -> int:
        return max(0, self.quota - len(self.noms))


@dataclass
class Ligne:
    role: models.Role
    cellules: List[Cellule]


@dataclass
class PlanningMois:
    annee: int
    mois: int
    dimanches: List[date]
    lignes: List[Ligne]
    nb_affectations: int
    uniques: Dict[date, str] = field(default_factory=dict)  # dimanche -> « Culte unique ICC x EJP »

    @property
    def est_vide(self) -> bool:
        return self.nb_affectations == 0

    @property
    def places_totales(self) -> int:
        return sum(c.quota for l in self.lignes for c in l.cellules)

    @property
    def places_manquantes(self) -> int:
        return sum(c.manque for l in self.lignes for c in l.cellules)

    @property
    def taux_couverture(self) -> int:
        total = self.places_totales
        return 100 if total == 0 else round(100 * (total - self.places_manquantes) / total)

    def par_dimanche(self) -> Dict[date, List[Cellule]]:
        """Vue « par dimanche » (utilisée pour l'affichage mobile)."""
        out: Dict[date, List] = {d: [] for d in self.dimanches}
        for ligne in self.lignes:
            for cell in ligne.cellules:
                out[cell.date].append((ligne.role, cell))
        return out


LIBELLE_CULTE_UNIQUE = "Culte unique ICC x EJP"


def cultes_uniques(db: Session, eglise_id: int, debut: date, fin: date) -> Dict[date, str]:
    return {u.date: (u.libelle or LIBELLE_CULTE_UNIQUE) for u in db.query(models.CulteUnique).filter(
        models.CulteUnique.eglise_id == eglise_id, models.CulteUnique.date >= debut, models.CulteUnique.date <= fin)}


def _sans_service(planning: PlanningMois) -> PlanningMois:
    """Un dimanche de culte unique n'a ni personne ni place à pourvoir."""
    if planning.uniques:
        for ligne in planning.lignes:
            for cell in ligne.cellules:
                if cell.date in planning.uniques:
                    cell.noms, cell.quota, cell.indisponibles = [], 0, []
    return planning


def construire_planning(db: Session, eglise_id: int, annee: int, mois: int,
                        proposition: Optional[List[Tuple[date, int, int]]] = None) -> PlanningMois:
    debut, fin = bornes_mois(annee, mois)
    dimanches = dimanches_du_mois(annee, mois)
    roles = roles_ordonnes(db, eglise_id)
    uniques = cultes_uniques(db, eglise_id, debut, fin)

    if proposition is not None:
        membres = {m.id: m for m in membres_ordonnes(db, eglise_id)}
        noms_p: Dict[tuple, List[str]] = defaultdict(list)
        for jour, role_id, membre_id in proposition:
            if membre_id in membres:
                noms_p[(role_id, jour)].append(nom_complet(membres[membre_id]))
        lignes = [
            Ligne(role=r, cellules=[Cellule(date=d, noms=sorted(noms_p.get((r.id, d), [])), quota=r.quota or 1)
                                    for d in dimanches])
            for r in roles
        ]
        return _sans_service(PlanningMois(annee, mois, dimanches, lignes,
                                          nb_affectations=len([a for a in proposition if a[0] not in uniques]),
                                          uniques=uniques))

    affectations = (
        db.query(models.Planning)
        .options(joinedload(models.Planning.membre))
        .filter(
            models.Planning.eglise_id == eglise_id,
            models.Planning.date >= debut,
            models.Planning.date <= fin,
        )
        .all()
    )
    noms: Dict[tuple, List[str]] = defaultdict(list)
    for p in affectations:
        if p.membre is not None:
            noms[(p.role_id, p.date)].append(nom_complet(p.membre))

    # Conflits : une indisponibilité déclarée APRÈS la génération (ou une personne cochée à la main) reste signalée.
    indispos = db.query(models.Indisponibilite).filter(
        models.Indisponibilite.eglise_id == eglise_id,
        models.Indisponibilite.date >= debut, models.Indisponibilite.date <= fin).all()
    indispo_gen = {(i.membre_id, i.date) for i in indispos if i.role_id is None}
    indispo_role = {(i.membre_id, i.date, i.role_id) for i in indispos if i.role_id is not None}
    conflits: Dict[tuple, List[str]] = defaultdict(list)
    for p in affectations:
        if p.membre is not None and ((p.membre_id, p.date) in indispo_gen
                                     or (p.membre_id, p.date, p.role_id) in indispo_role):
            conflits[(p.role_id, p.date)].append(nom_complet(p.membre))

    lignes = [
        Ligne(
            role=r,
            cellules=[Cellule(date=d, noms=sorted(noms.get((r.id, d), [])), quota=r.quota or 1,
                              indisponibles=sorted(conflits.get((r.id, d), []))) for d in dimanches],
        )
        for r in roles
    ]
    return _sans_service(PlanningMois(annee, mois, dimanches, lignes,
                                      nb_affectations=len([p for p in affectations if p.date not in uniques]),
                                      uniques=uniques))


# ---------------------------------------------------------------------------
# Génération automatique
# ---------------------------------------------------------------------------
Affectation = Tuple[date, int, int]  # (dimanche, role_id, membre_id)


def calculer_affectations(db: Session, eglise_id: int, annee: int, mois: int,
                          varier: bool = False) -> Tuple[List[Affectation], int]:
    """Calcule une combinaison pour le mois, sans rien enregistrer.

    Règles :
      * une personne ne sert qu'à un seul rôle par dimanche ;
      * les indisponibilités (générales ou par rôle) sont respectées ;
      * priorité à ceux qui ont le moins servi ce mois-ci ; puis, par défaut, à ceux
        qui n'ont pas servi dans ce rôle depuis le plus longtemps.
    Avec ``varier``, l'équité du mois est conservée mais l'ordre entre personnes
    à égalité est tiré au hasard, ce qui donne une combinaison différente.
    """
    debut, fin = bornes_mois(annee, mois)

    historique = (
        db.query(models.Planning)
        .filter(models.Planning.eglise_id == eglise_id, models.Planning.date < debut)
        .all()
    )
    dernier_global: Dict[int, date] = {}
    dernier_role: Dict[tuple, date] = {}
    for p in historique:
        if p.date > dernier_global.get(p.membre_id, date.min):
            dernier_global[p.membre_id] = p.date
        cle = (p.membre_id, p.role_id)
        if p.date > dernier_role.get(cle, date.min):
            dernier_role[cle] = p.date

    indispos = (
        db.query(models.Indisponibilite)
        .filter(
            models.Indisponibilite.eglise_id == eglise_id,
            models.Indisponibilite.date >= debut,
            models.Indisponibilite.date <= fin,
        )
        .all()
    )
    indispo_generale: Dict[date, Set[int]] = defaultdict(set)
    indispo_role: Dict[tuple, Set[int]] = defaultdict(set)
    for i in indispos:
        if i.role_id is None:
            indispo_generale[i.date].add(i.membre_id)
        else:
            indispo_role[(i.date, i.role_id)].add(i.membre_id)

    roles = roles_ordonnes(db, eglise_id)
    membres = membres_ordonnes(db, eglise_id)
    membres_par_role: Dict[int, List[models.Membre]] = defaultdict(list)
    for m in membres:
        for r in m.roles:
            membres_par_role[r.id].append(m)

    compteur_mois: Dict[int, int] = defaultdict(int)
    manquants = 0
    resultat: List[Affectation] = []

    sans_culte = {d for (d,) in db.query(models.DimancheSansCulte.date).filter(
        models.DimancheSansCulte.eglise_id == eglise_id)}
    sans_culte |= set(cultes_uniques(db, eglise_id, debut, fin))
    for dimanche in dimanches_du_mois(annee, mois):
        if dimanche in sans_culte:
            continue  # « pas de culte » ou culte unique ce dimanche : personne n'est planifié
        deja_pris: Set[int] = set()
        for role in roles:
            exclus = deja_pris | indispo_generale[dimanche] | indispo_role[(dimanche, role.id)]
            candidats = [m for m in membres_par_role[role.id] if m.id not in exclus]
            random.shuffle(candidats)  # départage aléatoire à égalité
            if varier:
                candidats.sort(key=lambda m: compteur_mois[m.id])
            else:
                candidats.sort(
                    key=lambda m: (
                        compteur_mois[m.id],
                        dernier_role.get((m.id, role.id), date.min),
                        dernier_global.get(m.id, date.min),
                    )
                )
            quota = role.quota or 1
            choisis = candidats[:quota]
            manquants += quota - len(choisis)
            for m in choisis:
                resultat.append((dimanche, role.id, m.id))
                deja_pris.add(m.id)
                dernier_global[m.id] = dimanche
                dernier_role[(m.id, role.id)] = dimanche
                compteur_mois[m.id] += 1

    return resultat, manquants


def _remplacer_mois(db: Session, eglise_id: int, annee: int, mois: int, affectations: List[Affectation]) -> None:
    debut, fin = bornes_mois(annee, mois)
    db.query(models.Planning).filter(
        models.Planning.eglise_id == eglise_id,
        models.Planning.date >= debut,
        models.Planning.date <= fin,
    ).delete(synchronize_session=False)
    uniques = cultes_uniques(db, eglise_id, debut, fin)
    for jour, role_id, membre_id in affectations:
        if jour in uniques:
            continue
        db.add(models.Planning(date=jour, membre_id=membre_id, role_id=role_id, eglise_id=eglise_id))


def generer_planning(db: Session, eglise_id: int, annee: int, mois: int) -> int:
    """Génère et enregistre directement le planning d'un mois (mois encore vide)."""
    affectations, manquants = calculer_affectations(db, eglise_id, annee, mois)
    _remplacer_mois(db, eglise_id, annee, mois, affectations)
    supprimer_proposition(db, eglise_id, annee, mois)
    db.commit()
    return manquants


# ---------------------------------------------------------------------------
# Propositions : une autre combinaison, enregistrée seulement si elle est validée
# ---------------------------------------------------------------------------
def affectations_actuelles(db: Session, eglise_id: int, annee: int, mois: int) -> List[Affectation]:
    debut, fin = bornes_mois(annee, mois)
    lignes = db.query(models.Planning).filter(
        models.Planning.eglise_id == eglise_id, models.Planning.date >= debut, models.Planning.date <= fin,
    ).all()
    return [(p.date, p.role_id, p.membre_id) for p in lignes if p.membre_id is not None]


def _ligne_proposition(db: Session, eglise_id: int, annee: int, mois: int) -> Optional[models.PropositionPlanning]:
    return db.query(models.PropositionPlanning).filter(
        models.PropositionPlanning.eglise_id == eglise_id,
        models.PropositionPlanning.annee == annee,
        models.PropositionPlanning.mois == mois,
    ).first()


def lire_proposition(db: Session, eglise_id: int, annee: int, mois: int) -> Optional[List[Affectation]]:
    ligne = _ligne_proposition(db, eglise_id, annee, mois)
    if not ligne:
        return None
    try:
        return [(date.fromisoformat(j), int(r), int(m)) for j, r, m in json.loads(ligne.data)]
    except (TypeError, ValueError):
        return None


def supprimer_proposition(db: Session, eglise_id: int, annee: int, mois: int) -> None:
    db.query(models.PropositionPlanning).filter(
        models.PropositionPlanning.eglise_id == eglise_id,
        models.PropositionPlanning.annee == annee,
        models.PropositionPlanning.mois == mois,
    ).delete(synchronize_session=False)


def proposer_planning(db: Session, eglise_id: int, annee: int, mois: int, essais: int = 40) -> Tuple[int, bool]:
    """Calcule une combinaison différente du planning validé (et de la proposition en cours).

    Retourne (places non pourvues, nouvelle combinaison trouvée).
    """
    a_eviter = [set(affectations_actuelles(db, eglise_id, annee, mois))]
    precedente = lire_proposition(db, eglise_id, annee, mois)
    if precedente is not None:
        a_eviter.append(set(precedente))

    meilleure, manquants_meilleure, nouvelle = None, 0, False
    for _ in range(essais):
        affectations, manquants = calculer_affectations(db, eglise_id, annee, mois, varier=True)
        if all(set(affectations) != e for e in a_eviter):
            meilleure, manquants_meilleure, nouvelle = affectations, manquants, True
            break
        if meilleure is None:
            meilleure, manquants_meilleure = affectations, manquants

    ligne = _ligne_proposition(db, eglise_id, annee, mois)
    if not ligne:
        ligne = models.PropositionPlanning(eglise_id=eglise_id, annee=annee, mois=mois)
        db.add(ligne)
    ligne.data = json.dumps([[j.isoformat(), r, m] for j, r, m in meilleure])
    ligne.created_at = datetime.utcnow()
    db.commit()
    return manquants_meilleure, nouvelle


def valider_proposition(db: Session, eglise_id: int, annee: int, mois: int) -> bool:
    proposition = lire_proposition(db, eglise_id, annee, mois)
    if proposition is None:
        return False
    membres = {m.id for m in membres_ordonnes(db, eglise_id)}
    roles = {r.id for r in roles_ordonnes(db, eglise_id)}
    propres = [a for a in proposition if a[1] in roles and a[2] in membres]
    _remplacer_mois(db, eglise_id, annee, mois, propres)
    supprimer_proposition(db, eglise_id, annee, mois)
    db.commit()
    return True


# ---------------------------------------------------------------------------
# Initialisation / migrations légères
# ---------------------------------------------------------------------------
_COLONNES_AJOUTEES = {
    "eglises": {
        "is_admin": "BOOLEAN DEFAULT FALSE",
        "is_verified": "BOOLEAN DEFAULT FALSE",
        "verification_code": "VARCHAR",
        "reset_token": "VARCHAR",
        "couleur": "VARCHAR",
        "organisation": "VARCHAR",
    },
    "roles": {"ordre": "INTEGER DEFAULT 0"},
    "membres": {"prenom": "VARCHAR", "archive": "BOOLEAN DEFAULT FALSE"},
    "cultes": {"ados": "INTEGER", "enfants": "INTEGER", "nouveaux": "INTEGER", "nouveaux_noms": "TEXT"},
    "sheet_sync": {"effectifs": "TEXT"},
    "evenements": {"repetition": "VARCHAR", "repete_jusqu": "DATE", "intervalle": "INTEGER", "exclus": "TEXT"},
}


def migrer_schema() -> None:
    """Crée les tables et ajoute les colonnes manquantes des anciennes versions.

    Plusieurs instances Vercel peuvent démarrer en même temps : sous Postgres, un verrou fait passer la migration
    une instance à la fois (les suivantes ne trouvent plus rien à faire)."""
    with engine.begin() as conn:
        if conn.dialect.name == "postgresql":
            conn.execute(text("SELECT pg_advisory_xact_lock(6900001)"))
        models.Base.metadata.create_all(bind=conn)
        inspecteur = inspect(conn)
        for table, colonnes in _COLONNES_AJOUTEES.items():
            if not inspecteur.has_table(table):
                continue
            existantes = {c["name"] for c in inspecteur.get_columns(table)}
            for nom, ddl in colonnes.items():
                if nom not in existantes:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {nom} {ddl}"))
                    log.info("Colonne ajoutée : %s.%s", table, nom)
        if inspecteur.has_table("eglises"):
            conn.execute(text("UPDATE eglises SET couleur = 'emeraude' WHERE couleur = 'sapin' OR couleur IS NULL"))


ROLES_PAR_DEFAUT_ICC = [
    "Prière des STAR",
    "Louange et adoration",
    "Annonces",
    "Prédication",
    "Sainte Cène",
    "Offrandes",
    "Accueil des nouveaux",
]


def creer_roles_par_defaut(db: Session, eglise_id: int, organisation: str = "ejp") -> None:
    noms = ROLES_PAR_DEFAUT_ICC if organisation == "icc" else ROLES_PAR_DEFAUT
    for ordre, nom in enumerate(noms):
        db.add(models.Role(nom=nom, quota=1, ordre=ordre, eglise_id=eglise_id))


def assurer_admin(db: Session) -> None:
    """Crée le compte administrateur défini par ADMIN_EMAIL/ADMIN_PASSWORD s'il n'existe pas.

    Ne modifie JAMAIS le mot de passe d'un compte existant.
    """
    if not (config.ADMIN_EMAIL and config.ADMIN_PASSWORD):
        return
    existant = db.query(models.Eglise).filter(models.Eglise.email == config.ADMIN_EMAIL).first()
    if existant:
        if not existant.is_admin:
            existant.is_admin = True
            db.commit()
        return
    admin = models.Eglise(
        nom_eglise=config.ADMIN_CHURCH_NAME,
        email=config.ADMIN_EMAIL,
        mot_de_passe_hash=hash_password(config.ADMIN_PASSWORD),
        is_admin=True,
        is_verified=True,
        organisation="ejp",
    )
    db.add(admin)
    db.flush()
    creer_roles_par_defaut(db, admin.id)
    db.commit()
    log.info("Compte administrateur créé : %s", config.ADMIN_EMAIL)


# ---------------------------------------------------------------------------
# Déroulé du culte
# ---------------------------------------------------------------------------
DEROULE_ETAPES_DEFAUT = [
    ("12:40", 10, "Prière des STAR", "prière", ""),
    ("13:00", 10, "Modération", "modération", ""),
    ("", 5, "EJP le Mag", None, "MCAD"),
    ("", 15, "Sainte Cène et offrandes", "cène", ""),
    ("", 20, "Louange et adoration", None, "Prodiges Musique"),
    ("", 60, "Prédication", "prédication", ""),
    ("", 10, "Accueil des nouveaux, annonces et clôture", "prédication", ""),
]


DEROULE_ETAPES_ICC = [
    ("08:30", 30, "Prière des STAR", "prière des star", ""),
    ("", 30, "Louange et adorations", "louange", ""),
    ("", 15, "Prière et annonces", "annonce", ""),
    ("", 20, "Louanges et prière", None, ""),
    ("", 60, "Prédication", "prédication", ""),
    ("", 10, "Sainte Cène", "cène", ""),
    ("", 10, "Offrandes", "offrande", ""),
    ("", 10, "Accueil des nouveaux", "accueil", ""),
    ("", 5, "Prière de clôture", None, ""),
]


def deroule_par_defaut(roles: List[models.Role], organisation: str = "ejp", nom_eglise: str = "") -> dict:
    def role_pour(motcle):
        if not motcle:
            return None
        for r in roles:
            if motcle in r.nom.lower():
                return r.id
        return None

    etapes = DEROULE_ETAPES_ICC if organisation == "icc" else DEROULE_ETAPES_DEFAUT
    base = {
        "modele": organisation if organisation in ("ejp", "icc") else "ejp",
        "photo": "",
        "pied_titre": "",
        "pied_lignes": [],
        "etapes": [
            {"debut": debut, "duree": duree, "titre": titre, "role_id": role_pour(motcle), "personne": personne}
            for debut, duree, titre, motcle, personne in etapes
        ],
    }
    if organisation == "icc":
        base.update({
            "titre": nom_eglise or "ICC Saint-Étienne", "sous_titre": "Culte",
            "couleur": "#0F3D26", "couleur2": "#9E7432",
            "pied_titre": "Famille de disciples en service", "pied_lignes": ["Hommes : ", "Femmes : "],
        })
    else:
        base.update({"titre": "Déroulé " + (nom_eglise or "EJP Saint-Étienne"), "sous_titre": "Culte",
                     "couleur": "#8B5E3C", "couleur2": "#8B5E3C"})
    return base


def marquer_culte_unique(db: Session, eglise_id: int, jour: date) -> bool:
    """Marque un culte unique : les affectations du jour sont mises de côté (rien n'est perdu)."""
    if db.query(models.CulteUnique).filter(models.CulteUnique.eglise_id == eglise_id,
                                           models.CulteUnique.date == jour).first():
        return False
    lignes = db.query(models.Planning).filter(models.Planning.eglise_id == eglise_id, models.Planning.date == jour).all()
    sauvegarde = json.dumps([[p.role_id, p.membre_id] for p in lignes if p.membre_id is not None])
    db.add(models.CulteUnique(eglise_id=eglise_id, date=jour, libelle=LIBELLE_CULTE_UNIQUE, sauvegarde=sauvegarde))
    for p in lignes:
        db.delete(p)
    db.commit()
    return True


def annuler_culte_unique(db: Session, eglise_id: int, jour: date) -> int:
    """Annule le culte unique et remet les personnes qui étaient prévues (si elles et leur rôle existent encore)."""
    u = db.query(models.CulteUnique).filter(models.CulteUnique.eglise_id == eglise_id,
                                            models.CulteUnique.date == jour).first()
    if not u:
        return 0
    try:
        anciennes = json.loads(u.sauvegarde or "[]")
    except ValueError:
        anciennes = []
    membres = {m.id for m in membres_ordonnes(db, eglise_id)}
    roles = {r.id for r in roles_ordonnes(db, eglise_id)}
    deja = {(p.role_id, p.membre_id) for p in db.query(models.Planning).filter(
        models.Planning.eglise_id == eglise_id, models.Planning.date == jour)}
    remis = 0
    for role_id, membre_id in anciennes:
        if role_id in roles and membre_id in membres and (role_id, membre_id) not in deja:
            db.add(models.Planning(date=jour, role_id=role_id, membre_id=membre_id, eglise_id=eglise_id))
            remis += 1
    db.delete(u)
    db.commit()
    return remis


def _sans_accent(texte: str) -> str:
    import unicodedata
    return unicodedata.normalize("NFKD", texte).encode("ascii", "ignore").decode().lower()


@dataclass
class Predication:
    annee: int
    mois: int
    roles: List[str]
    dimanches: List[Tuple[date, List[str], Optional[str]]]  # (dimanche, prédicateurs, libellé culte unique)

    @property
    def predicateurs(self) -> Dict[str, List[date]]:
        """Chaque prédicateur et ses dimanches, dans l'ordre de passage."""
        par_nom: Dict[str, List[date]] = {}
        for jour, noms, unique in self.dimanches:
            if not unique:
                for nom in noms:
                    par_nom.setdefault(nom, []).append(jour)
        return par_nom


def planning_predication(db: Session, eglise_id: int, annee: int, mois: int) -> Predication:
    """Le planning du mois limité aux rôles de prédication (« Prédication », « Prédication - Exhortation »…)."""
    vue = construire_planning(db, eglise_id, annee, mois)
    lignes = [l for l in vue.lignes if "predic" in _sans_accent(l.role.nom)]
    dimanches = []
    for j, jour in enumerate(vue.dimanches):
        noms: List[str] = []
        for l in lignes:
            for nom in l.cellules[j].noms:
                if nom not in noms:
                    noms.append(nom)
        dimanches.append((jour, noms, vue.uniques.get(jour)))
    return Predication(annee, mois, [l.role.nom for l in lignes], dimanches)


def affectations_du_jour(db: Session, eglise_id: int, jour: date) -> Dict[int, str]:
    lignes = (
        db.query(models.Planning)
        .options(joinedload(models.Planning.membre))
        .filter(models.Planning.eglise_id == eglise_id, models.Planning.date == jour)
        .all()
    )
    out: Dict[int, List[str]] = defaultdict(list)
    for p in lignes:
        if p.membre:
            out[p.role_id].append(p.membre.prenom or p.membre.nom)
    return {rid: " et ".join(sorted(noms)) for rid, noms in out.items()}


# ---------------------------------------------------------------------------
# Calendrier des événements
# ---------------------------------------------------------------------------
@dataclass
class ItemCalendrier:
    debut: date
    fin: date
    titre: str
    heure: Optional[str] = None
    lieu: Optional[str] = None
    details: Optional[str] = None
    id: Optional[int] = None  # None : culte unique (géré depuis le planning)
    repetition: str = ""  # libellé, ex. « Tous les derniers lundis du mois »

    @property
    def unique(self) -> bool:
        return self.id is None

    def couvre(self, jour: date) -> bool:
        return self.debut <= jour <= self.fin


@dataclass
class CalendrierMois:
    annee: int
    mois: int
    semaines: List[List[date]]  # semaines du lundi au dimanche, jours hors du mois compris
    items: List[ItemCalendrier]

    def du_jour(self, jour: date) -> List[ItemCalendrier]:
        return [i for i in self.items if i.couvre(jour)]


def heure_fr(heure: Optional[str]) -> str:
    """« 19:30 » -> « 19h30 », « 10:00 » -> « 10h »."""
    if not heure:
        return ""
    h, _, m = heure.partition(":")
    return f"{int(h)}h{m if m and m != '00' else ''}"


REPETITIONS = ("semaine", "mois_rang", "mois_dernier")
_RANGS = ["1er", "2e", "3e", "4e", "5e"]


def libelle_repetition(repetition: Optional[str], debut: date, intervalle: Optional[int] = 1) -> str:
    jour = JOURS_FR[debut.weekday()].lower()
    n = intervalle or 1
    if repetition == "semaine":
        return f"Tous les {jour}s" if n == 1 else f"Un {jour} sur {n}"
    quand = f"Le {_RANGS[(debut.day - 1) // 7]} {jour}" if repetition == "mois_rang" else f"Le dernier {jour}"
    if repetition in ("mois_rang", "mois_dernier"):
        return f"{quand} de chaque mois" if n == 1 else f"{quand} du mois, tous les {n} mois"
    return ""


def occurrences(repetition: str, debut: date, premier: date, dernier: date,
                jusqu: Optional[date] = None, intervalle: Optional[int] = 1) -> List[date]:
    """Dates d'un événement répété comprises entre ``premier`` et ``dernier`` (jamais avant ``debut``)."""
    fin = min(dernier, jusqu) if jusqu else dernier
    n = max(1, intervalle or 1)
    out: List[date] = []
    if repetition == "semaine":
        j = max(premier, debut)
        j += timedelta(days=(debut.weekday() - j.weekday()) % 7)
        while j <= fin:
            if ((j - debut).days // 7) % n == 0:
                out.append(j)
            j += timedelta(days=7)
        return out
    rang = (debut.day - 1) // 7
    a, m = premier.year, premier.month
    while date(a, m, 1) <= fin:
        jours = [d for d in calendar.Calendar(0).itermonthdates(a, m) if d.month == m and d.weekday() == debut.weekday()]
        j = jours[-1] if repetition == "mois_dernier" else (jours[rang] if rang < len(jours) else None)
        ecart = (a - debut.year) * 12 + m - debut.month
        if j and ecart % n == 0 and debut <= j and premier <= j <= fin:
            out.append(j)
        a, m = (a + 1, 1) if m == 12 else (a, m + 1)
    return out


def calendrier_mois(db: Session, eglise_id: int, annee: int, mois: int) -> CalendrierMois:
    premier = date(annee, mois, 1)
    dernier = date(annee, mois, calendar.monthrange(annee, mois)[1])
    E = models.Evenement
    evts = (db.query(E)
            .filter(E.eglise_id == eglise_id, E.date <= dernier,
                    ((E.repetition.is_(None)) & (func.coalesce(E.date_fin, E.date) >= premier))
                    | ((E.repetition.isnot(None)) & ((E.repete_jusqu.is_(None)) | (E.repete_jusqu >= premier))))
            .all())
    items = []
    for e in evts:
        if e.repetition in REPETITIONS:
            lib = libelle_repetition(e.repetition, e.date, e.intervalle)
            exclus = set((e.exclus or "").split(","))
            for j in occurrences(e.repetition, e.date, premier, dernier, e.repete_jusqu, e.intervalle):
                if j.isoformat() in exclus:
                    continue
                items.append(ItemCalendrier(j, j, e.titre, e.heure, e.lieu, e.details, e.id, lib))
        else:
            items.append(ItemCalendrier(e.date, max(e.date, e.date_fin or e.date), e.titre, e.heure, e.lieu,
                                        e.details, e.id))
    for cu in (db.query(models.CulteUnique)
               .filter(models.CulteUnique.eglise_id == eglise_id, models.CulteUnique.date >= premier,
                       models.CulteUnique.date <= dernier)):
        items.append(ItemCalendrier(cu.date, cu.date, cu.libelle or "Culte unique ICC x EJP"))
    items.sort(key=lambda i: (i.debut, i.heure or "99", i.titre.lower()))
    semaines = calendar.Calendar(0).monthdatescalendar(annee, mois)
    return CalendrierMois(annee, mois, semaines, items)
