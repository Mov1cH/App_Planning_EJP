"""Culte unique ICC x EJP : personne n'est en service, rien n'est perdu à l'annulation."""
from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import exports, models, services


def _base(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path}/u.db")
    models.Base.metadata.create_all(bind=eng)
    db = sessionmaker(bind=eng)()
    eg = models.Eglise(nom_eglise="A", email="a@t.fr", mot_de_passe_hash="x"); db.add(eg); db.commit()
    roles = [models.Role(nom=n, eglise_id=eg.id, quota=1, ordre=i) for i, n in enumerate(["Modération", "Prière"])]
    db.add_all(roles); db.commit()
    for p in ["Anne", "Paul", "Liza", "Marc"]:
        m = models.Membre(prenom=p, nom="X", eglise_id=eg.id); m.roles = roles; db.add(m)
    db.commit()
    return db, eg.id


def test_culte_unique_vide_le_dimanche_et_restaure(tmp_path):
    db, eid = _base(tmp_path)
    services.generer_planning(db, eid, 2026, 12)
    jour = date(2026, 12, 13)
    avant = sorted((p.role_id, p.membre_id) for p in db.query(models.Planning).filter(models.Planning.date == jour))
    assert len(avant) == 2

    assert services.marquer_culte_unique(db, eid, jour)
    vue = services.construire_planning(db, eid, 2026, 12)
    assert vue.uniques == {jour: "Culte unique ICC x EJP"}
    assert all(not c.noms and c.quota == 0 for l in vue.lignes for c in l.cellules if c.date == jour)
    assert vue.places_totales == 2 * 3  # 3 autres dimanches
    assert "Culte unique ICC x EJP" in exports.planning_csv(vue).decode("utf-8-sig")
    assert exports.planning_pdf("A", vue, {"acc": "#1F4D3A", "light": "#BFD6C9", "soft": "#E3EEE7", "ink": "#123"},
                                prochain=jour)[:4] == b"%PDF"

    # Une nouvelle combinaison ne planifie personne ce jour-là
    services.proposer_planning(db, eid, 2026, 12)
    assert all(j != jour for j, _, _ in services.lire_proposition(db, eid, 2026, 12))
    services.valider_proposition(db, eid, 2026, 12)
    assert not db.query(models.Planning).filter(models.Planning.date == jour).count()

    # Annulation : les personnes prévues reviennent
    assert services.annuler_culte_unique(db, eid, jour) == 2
    apres = sorted((p.role_id, p.membre_id) for p in db.query(models.Planning).filter(models.Planning.date == jour))
    assert apres == avant
    assert services.construire_planning(db, eid, 2026, 12).uniques == {}


def test_planning_predication_en_image(tmp_path):
    db, eid = _base(tmp_path)
    r = models.Role(nom="Prédication - Exhortation", eglise_id=eid, quota=1, ordre=9); db.add(r); db.commit()
    for m in db.query(models.Membre):
        m.roles.append(r)
    db.commit()
    services.generer_planning(db, eid, 2026, 12)
    services.marquer_culte_unique(db, eid, date(2026, 12, 20))
    pred = services.planning_predication(db, eid, 2026, 12)
    assert pred.roles == ["Prédication - Exhortation"]
    assert sum(len(v) for v in pred.predicateurs.values()) == 3  # 4 dimanches dont 1 culte unique
    couleur = {"acc": "#1F4D3A", "light": "#BFD6C9", "soft": "#E3EEE7", "ink": "#123"}
    nom, dates = next(iter(pred.predicateurs.items()))
    jpg = exports.image_predication("A", couleur, "ejp", 2026, 12, [(j, "Prédication", False) for j in dates],
                                    nom, "Ton planning de prédication", "-")
    assert jpg[:3] == b"\xff\xd8\xff"
